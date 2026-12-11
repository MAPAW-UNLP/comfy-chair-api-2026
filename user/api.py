import jwt
from datetime import datetime, timedelta
from django.conf import settings
from django.http import JsonResponse
from rest_framework.views import APIView
from rest_framework import generics, status
from .models import User
from .serializers import UserSerializer, LoginSerializer
from reviewer.models import Review, Bid
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.db import transaction
from chair.models import ReviewAssignment
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from django.contrib.auth.hashers import check_password
from rest_framework.views import APIView
from rest_framework.response import Response
from .models import User
from .serializers import UserSerializer
from rest_framework.permissions import AllowAny
from .permissions import IsAdminUser
from .middleware import ACCOUNT_DISABLED_ERROR
from .disable import (
    DISABLE_REASON_MAX_LENGTH,
    DISABLE_REASON_MIN_LENGTH,
    ChairConflictError,
    clean_disable_reason,
    close_disable_records,
    current_disable_record,
    current_disable_records_by_user,
    disable_reason_data,
    disable_user,
    get_disable_check,
)
from .chair_requests import ChairRequestError, pending_request_data, request_conference_chair
from .appeals import (
    AppealError,
    clean_message,
    clean_reason,
    create_appeal,
    get_user_from_appeal_token,
    make_appeal_token,
    resolve_appeal,
    send_appeal_response,
)
from .models import AccountAppeal
from conference_session.models import Session
from .access import IsConferenceChair, author_articles
from article.models import Article, ArticleHistory
from django.utils import timezone
from chair.models import ReviewerInvitation

class UserRegisterAPI(generics.CreateAPIView):
    queryset = User.objects.all()
    serializer_class = UserSerializer

    def perform_create(self, serializer):
        serializer.create(self.request.data, role="user")  

class AdminRegisterAPI(generics.CreateAPIView):
    queryset = User.objects.all()
    serializer_class = UserSerializer

    def perform_create(self, serializer):
        serializer.create(self.request.data, role="admin")  

class LoginAPI(APIView):
    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={"request": request})
        if serializer.is_valid():
            user = serializer.validated_data["user"]

            payload = {
                "user_id": user.id,
                "rol": user.role,
                "exp": datetime.utcnow() + timedelta(seconds=settings.JWT_EXP_DELTA_SECONDS),
                "iat": datetime.utcnow()
            }
            token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

            return JsonResponse({
                "status": "ok",
                "token": token,
                "user": {
                    "id": user.id,
                    "email": user.email,
                    "full_name": user.full_name,
                    "affiliation": user.affiliation,
                    "role": user.role,
                } 
            }, status=200)

        # authenticate() también rechaza a los usuarios deshabilitados. Solo se avisa
        # que la cuenta está deshabilitada si la contraseña es correcta, para no
        # revelar qué cuentas existen.
        email = request.data.get("email")
        password = request.data.get("password")
        disabled_user = User.objects.filter(email=email, is_active=False).first() if email and password else None
        if disabled_user and disabled_user.check_password(password):
            # Grupo 3 (2026): appeal_token habilita a enviar un reclamo al admin.
            # El motivo de la deshabilitación no se devuelve: el usuario lo pide por el soporte.
            return JsonResponse(
                {**ACCOUNT_DISABLED_ERROR, 'appeal_token': make_appeal_token(disabled_user)}, status=403
            )

        return JsonResponse(
            {"error": "Email o contraseña incorrecto."},
            status=401
        )

class GetUserIdAPI(APIView):
    def get(self, request):
        user_id = getattr(request, 'user_id', None)
        if not user_id:
            return JsonResponse({'error': 'Usuario no autenticado'}, status=401)
        
        try:
            usuario = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'Usuario no encontrado'}, status=404)
        
        return JsonResponse({
            'id': usuario.id,
            'full_name': usuario.full_name,
            'email': usuario.email,
            'affiliation': usuario.affiliation,
            'role': usuario.role,
        }, status=200)
    
class GetUserListAPI(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        usuarios = list(User.objects.all().order_by('full_name', 'id'))
        disable_records = current_disable_records_by_user(usuarios)  # Grupo 3 (2026): motivo de deshabilitación
        usuarios_data = [
            {
                'id': usuario.id,
                'full_name': usuario.full_name,
                'email': usuario.email,
                'affiliation': usuario.affiliation,
                'role': usuario.role,
                'is_active': usuario.is_active,
                **disable_reason_data(disable_records.get(usuario.id)),
            } for usuario in usuarios
        ]
        return JsonResponse(usuarios_data, safe=False, status=200)

class UserActivityAPI(APIView):
    """
    Actividad global para administradores y chairs dentro de su ámbito.
    La actividad individual es visible para el propio usuario, administradores
    y chairs únicamente dentro de sus conferencias o sesiones.
    """

    CATEGORY_EVENTS = {
        'loads': ('draft_created', 'submitted', 'camera_ready_uploaded'),
        'edits': ('article_edited', 'review_updated'),
        'reviews': (
            'review_draft_saved',
            'review_received',
            'reviewer_assigned',
        ),
        'verdicts': ('final_verdict',),
    }

    def get(self, request, user_id=None):
        requester_id = getattr(request, 'user_id', None)

        if not requester_id:
            return JsonResponse(
                {'error': 'Usuario no autenticado'},
                status=401,
            )

        requester = User.objects.filter(pk=requester_id).first()

        if requester is None:
            return JsonResponse(
                {'error': 'Usuario no autenticado'},
                status=401,
            )

        is_admin = requester.role == 'admin'

        # Un chair puede estar asignado a una conferencia, a sesiones o a ambas.
        chair_scope = (
            Q(article__session__conference__chairs__id=requester.id)
            | Q(article__session__chairs__id=requester.id)
        )

        has_chair_scope = (
            requester.conferences.exists()
            or requester.session.exists()
        )

        events = ArticleHistory.objects.select_related(
            'created_by',
            'reviewed_by',
            'article',
            'article__session',
            'article__session__conference',
        )

        target_user = None

        if user_id is None:
            # Actividad global: el admin ve todo; el chair, solo su ámbito.
            if not is_admin:
                if not has_chair_scope:
                    return JsonResponse(
                        {
                            'error': (
                                'No tenés permisos para consultar '
                                'la actividad global'
                            )
                        },
                        status=403,
                    )

                events = events.filter(chair_scope)

        else:
            target_user = User.objects.filter(pk=user_id).first()

            if target_user is None:
                return JsonResponse(
                    {'error': 'Usuario no encontrado'},
                    status=404,
                )

            # Cada usuario puede consultar su propio historial.
            # Un admin puede consultar el historial de cualquiera.
            # Un chair puede consultar a otra persona solo en su ámbito.
            if not is_admin and requester.id != target_user.id:
                if not has_chair_scope:
                    return JsonResponse(
                        {
                            'error': (
                                'No tenés permisos para consultar '
                                'la actividad de este usuario'
                            )
                        },
                        status=403,
                    )

                events = events.filter(chair_scope)

            events = events.filter(
                Q(created_by_id=target_user.id)
                | Q(
                    event_type='reviewer_assigned',
                    reviewed_by_id=target_user.id,
                )
            )
        events = events.distinct().order_by('-created_at', '-id')

        search = request.query_params.get('search', '').strip()

        if search:
            events = events.filter(
                Q(article__title__icontains=search)
                | Q(created_by__full_name__icontains=search)
                | Q(created_by__email__icontains=search)
                | Q(reviewed_by__full_name__icontains=search)
                | Q(reviewed_by__email__icontains=search)
            )

        conference_id = request.query_params.get('conference_id')

        if conference_id and conference_id != 'all':
            try:
                conference_id = int(conference_id)
            except (TypeError, ValueError):
                return JsonResponse(
                    {'error': 'conference_id debe ser un número entero'},
                    status=400,
                )

            # Este filtro reduce los eventos autorizados; no amplía
            # el alcance de un chair.
            events = events.filter(
                article__session__conference_id=conference_id,
            )

        days_param = request.query_params.get('days')

        if days_param not in (None, ''):
            try:
                days = int(days_param)
            except (TypeError, ValueError):
                return JsonResponse(
                    {'error': 'days debe ser un número entero'},
                    status=400,
                )

            if days < 0:
                return JsonResponse(
                    {'error': 'days no puede ser negativo'},
                    status=400,
                )

            if days > 0:
                since = timezone.now() - timedelta(days=days)
                events = events.filter(created_at__gte=since)

        summary = events.aggregate(
            total=Count('id', distinct=True),
            loads=Count(
                'id',
                distinct=True,
                filter=Q(
                    event_type__in=self.CATEGORY_EVENTS['loads']
                ),
            ),
            edits=Count(
                'id',
                distinct=True,
                filter=Q(
                    event_type__in=self.CATEGORY_EVENTS['edits']
                ),
            ),
            reviews=Count(
                'id',
                distinct=True,
                filter=Q(
                    event_type__in=self.CATEGORY_EVENTS['reviews']
                ),
            ),
            verdicts=Count(
                'id',
                distinct=True,
                filter=Q(
                    event_type__in=self.CATEGORY_EVENTS['verdicts']
                ),
            ),
        )

        category = request.query_params.get('category', 'all')

        if category != 'all':
            event_types = self.CATEGORY_EVENTS.get(category)

            if event_types is None:
                return JsonResponse(
                    {'error': 'Categoría inválida'},
                    status=400,
                )

            events = events.filter(event_type__in=event_types)

        try:
            page = max(int(request.query_params.get('page', 1)), 1)
            size = min(
                max(int(request.query_params.get('size', 25)), 1),
                100,
            )
        except (TypeError, ValueError):
            return JsonResponse(
                {'error': 'page y size deben ser números enteros'},
                status=400,
            )

        count = events.count()
        start = (page - 1) * size
        page_events = events[start:start + size]

        labels = {
            'draft_created': 'Carga',
            'submitted': 'Carga',
            'article_edited': 'Edición',
            'review_updated': 'Edición',
            'review_draft_saved': 'Revisión',
            'review_received': 'Revisión',
            'reviewer_assigned': 'Revisión',
            'final_verdict': 'Veredicto',
            'camera_ready_uploaded': 'Carga',
        }

        results = []

        for event in page_events:
            article = event.article
            session = article.session
            conference = session.conference if session else None

            results.append({
                'id': event.id,
                'event_type': event.event_type,
                'category': labels.get(
                    event.event_type,
                    'Actividad',
                ),
                'created_at': event.created_at,
                'metadata': event.metadata or {},
                'verdict': (
                    event.metadata.get('status')
                    if event.event_type == 'final_verdict'
                    else None
                ),
                'user': (
                    {
                        'id': event.created_by.id,
                        'full_name': event.created_by.full_name,
                        'email': event.created_by.email,
                    }
                    if event.created_by
                    else None
                ),
                'reviewed_by': (
                    {
                        'id': event.reviewed_by.id,
                        'full_name': event.reviewed_by.full_name,
                        'email': event.reviewed_by.email,
                    }
                    if event.reviewed_by
                    else None
                ),
                'article': {
                    'id': article.id,
                    'title': article.title,
                },
                'conference': (
                    {
                        'id': conference.id,
                        'title': conference.title,
                    }
                    if conference
                    else None
                ),
                'session': (
                    {
                        'id': session.id,
                        'title': session.title,
                    }
                    if session
                    else None
                ),
            })

        response_data = {
            'count': count,
            'page': page,
            'size': size,
            'summary': summary,
            'results': results,
        }

        if target_user is not None:
            response_data['user'] = {
                'id': target_user.id,
                'full_name': target_user.full_name,
                'email': target_user.email,
                'affiliation': target_user.affiliation,
                'role': target_user.role,
                'is_active': target_user.is_active,
            }

        return JsonResponse(response_data)

class DisableCheckAPI(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request, user_id):
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'Usuario no encontrado'}, status=404)

        return JsonResponse(get_disable_check(user), status=200)

class UpdateUserStatusAPI(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, user_id):
        is_active = request.data.get('is_active')
        if not isinstance(is_active, bool):
            return JsonResponse({'error': 'El campo is_active es obligatorio y debe ser true o false.'}, status=400)

        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'Usuario no encontrado'}, status=404)

        if not is_active and user.id == request.user_id:
            return JsonResponse({'error': 'No podés deshabilitar tu propia cuenta.'}, status=400)

        # Grupo 3 (2026): al deshabilitar, el motivo es obligatorio (lo ve el admin y el usuario).
        reason = None
        if not is_active:
            reason = clean_disable_reason(request.data.get('reason'))
            if reason is None:
                return JsonResponse({
                    'error': f'El motivo es obligatorio y debe tener entre {DISABLE_REASON_MIN_LENGTH} '
                             f'y {DISABLE_REASON_MAX_LENGTH} caracteres.',
                    'code': 'invalid_disable_reason',
                }, status=400)

        admin = User.objects.filter(pk=request.user_id).first()
        summary = {}
        with transaction.atomic():
            if is_active:
                # Al rehabilitar solo cambia el estado: no se restauran roles.
                user.is_active = True
                user.save(update_fields=['is_active'])
                close_disable_records(user, admin)
                # El reclamo pendiente no se resuelve: el admin todavía tiene que responderle por email.
            else:
                try:
                    summary = disable_user(user, reason, admin)
                except ChairConflictError as error:
                    return JsonResponse({
                        'error': 'No se puede deshabilitar al usuario: es el único chair de las siguientes conferencias o sesiones.',
                        'conflicts': error.conflicts,
                    }, status=409)

        return JsonResponse({
            'message': 'Usuario habilitado correctamente.' if is_active else 'Usuario deshabilitado correctamente.',
            'user': {
                'id': user.id,
                'full_name': user.full_name,
                'email': user.email,
                'affiliation': user.affiliation,
                'role': user.role,
                'is_active': user.is_active,
                **disable_reason_data(current_disable_record(user)),
            },
            **summary,
        }, status=200)

# Grupo 3 (2026): el usuario deshabilitado envía un reclamo (ruta pública).
class AccountAppealAPI(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        try:
            user = get_user_from_appeal_token(request.data.get('appeal_token'))
            appeal = create_appeal(
                user,
                clean_message(request.data.get('message')),
                clean_reason(request.data.get('reason')),
            )
        except AppealError as error:
            return JsonResponse({'error': str(error), 'code': error.code}, status=error.status)

        return JsonResponse({
            'message': 'Reclamo enviado. El administrador te responderá por correo.',
            'id': appeal.id,
        }, status=201)


# Grupo 3 (2026): el admin marca el reclamo como resuelto.
class ResolveAccountAppealAPI(APIView):
    permission_classes = [IsAdminUser]

    def post(self, request, appeal_id):
        appeal = AccountAppeal.objects.select_related('user').filter(pk=appeal_id).first()
        if appeal is None:
            return JsonResponse({'error': 'Reclamo no encontrado'}, status=404)

        resolve_appeal(appeal, User.objects.get(pk=request.user_id))
        return JsonResponse({
            'id': appeal.id,
            'resolved_at': appeal.resolved_at.isoformat(),
        }, status=200)


# Grupo 3 (2026): el admin responde el reclamo y se envía por correo al usuario.
class RespondAccountAppealAPI(APIView):
    permission_classes = [IsAdminUser]

    def post(self, request, appeal_id):
        appeal = AccountAppeal.objects.select_related('user').filter(pk=appeal_id).first()
        if appeal is None:
            return JsonResponse({'error': 'Reclamo no encontrado'}, status=404)

        try:
            send_appeal_response(appeal, request.data.get('response'), User.objects.get(pk=request.user_id))
        except AppealError as error:
            return JsonResponse({'error': str(error), 'code': error.code}, status=error.status)

        return JsonResponse({
            'id': appeal.id,
            'resolved_at': appeal.resolved_at.isoformat(),
            'response_sent_at': appeal.response_sent_at.isoformat(),
        }, status=200)


class ChairReplacementRequestAPI(APIView):
    permission_classes = [IsAdminUser]

    def post(self, request, user_id):
        session_id = request.data.get('session_id')
        if not isinstance(session_id, int) or isinstance(session_id, bool):
            return JsonResponse({'error': 'El campo session_id es obligatorio y debe ser un número.'}, status=400)

        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'Usuario no encontrado'}, status=404)

        session = Session.objects.select_related('conference').filter(pk=session_id).first()
        if session is None:
            return JsonResponse({'error': 'Sesión no encontrada'}, status=404)

        admin = User.objects.get(pk=request.user_id)
        try:
            with transaction.atomic():
                chair_request, chairs, created = request_conference_chair(user, session, admin)
        except ChairRequestError as error:
            return JsonResponse({'error': str(error)}, status=400)

        return JsonResponse({
            **pending_request_data(chair_request),
            'session_id': session.id,
            'session_title': session.title,
            'conference_id': session.conference_id,
            'conference_title': session.conference.title,
            'notified_chairs': [chair.full_name for chair in chairs],
        }, status=201 if created else 200)

class GetUserFullDataAPI(APIView):
    def get(self, request):
        user_id = getattr(request, 'user_id', None)
        if not user_id:
            return JsonResponse({'error': 'Usuario no autenticado'}, status=401)

        try:
            usuario = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'Usuario no encontrado'}, status=404)

        # Subquery para obtener score y opinion si ya existe revisión
        reviews_subquery = Review.objects.filter(
            reviewer=usuario,
            article=OuterRef('article')
        ).values('score', 'opinion')[:1]

        # Artículos donde el usuario es autor
        authored_articles = author_articles(usuario).exclude(session=None).select_related('session__conference')

        # Artículos asignados al usuario como revisor
        assigned_reviews = ReviewAssignment.objects.filter(reviewer=usuario, deleted=False).exclude(article__session=None).annotate(
            score=Subquery(reviews_subquery.values('score')),
            opinion=Subquery(reviews_subquery.values('opinion'))
        ).select_related('article__session__conference')

        # Conferencias donde es chair general
        conference_chairs = usuario.conferences.all().values('id', 'title')

        # Sesiones donde es chair
        session_chairs = usuario.session.all().select_related('conference').values(
            'id', 'title', 'conference__id', 'conference__title')

        # Estructura jerárquica: conferencia → sesión → roles → artículos
        conferences_data = {}

        # Procesar artículos donde es autor
        for art in authored_articles:
            conf = art.session.conference
            sess = art.session
            conf_entry = conferences_data.setdefault(conf.id, {
                'conference_id': conf.id,
                'conference_name': conf.title,
                'roles': [],
                'sessions': {}
            })
            sess_entry = conf_entry['sessions'].setdefault(sess.id, {
                'session_id': sess.id,
                'session_name': sess.title,
                'roles': {}
            })
            role_entry = sess_entry['roles'].setdefault('autor', [])
            role_entry.append({
                'id': art.id,
                'title': art.title,
                'status': art.status,
                'type': art.type,
            })

        # Procesar artículos donde es revisor
        for assign in assigned_reviews:
            art = assign.article
            conf = art.session.conference
            sess = art.session
            conf_entry = conferences_data.setdefault(conf.id, {
                'conference_id': conf.id,
                'conference_name': conf.title,
                'roles': [],
                'sessions': {}
            })
            sess_entry = conf_entry['sessions'].setdefault(sess.id, {
                'session_id': sess.id,
                'session_name': sess.title,
                'roles': {}
            })
            role_entry = sess_entry['roles'].setdefault('revisor', [])
            role_entry.append({
                'id': art.id,
                'title': art.title,
                'score': assign.score,
                'opinion': assign.opinion,
            })

        # Procesar conferencias donde el usuario es chair 
        for conference in conference_chairs:
            conf_entry = conferences_data.setdefault(conference['id'], {
                'conference_id': conference['id'],
                'conference_name': conference['title'],
                'roles': [],
                'sessions': {}
            })
            conf_entry['roles'].append('chair')

        # Procesar sesiones donde el usuario es chair
        for session in session_chairs:
            conf_entry = conferences_data.setdefault(session['conference__id'], {
                'conference_id': session['conference__id'],
                'conference_name': session['conference__title'],
                'roles': [],
                'sessions': {}
            })
            conf_entry['roles'].append('chair')

            sess_entry = conf_entry['sessions'].setdefault(session['id'], {
                'session_id': session['id'],
                'session_name': session['title'],
                'roles': {}
            })
            sess_entry['roles'].setdefault('chair', [])

        # Convertir dicts a listas
        conferences_list = []
        for conf_data in conferences_data.values():
            sessions_list = []
            for sess_data in conf_data['sessions'].values():
                roles_list = []
                for role, arts in sess_data['roles'].items():
                    roles_list.append({'role': role, 'articles': arts})
                sess_data['roles'] = roles_list
                sessions_list.append(sess_data)
            conf_data['sessions'] = sessions_list
            conferences_list.append(conf_data)

        # Estructura final del usuario
        data = {
            'user': {
                'id': usuario.id,
                'full_name': usuario.full_name,
                'email': usuario.email,
                'affiliation': usuario.affiliation,
                'role': usuario.role,
                'is_conference_chair': conference_chairs.exists(),
                'conference_chair_of': list(conference_chairs),
                'is_session_chair': session_chairs.exists(),
                'session_chair_of': list(session_chairs),
            },
            'conferences': conferences_list
        }

        return JsonResponse(data, safe=False, status=200)

# Lo agregamos desde el grupo 3 para obtener usuarios que sean solo user, se ordena alfabeticamente
# Grupo 3 (2026): es el endpoint de los selectores de usuarios; no incluye a los deshabilitados
class GetUsersNoAdminAPI(APIView):
    def get(self, request):
        users = User.objects.filter(role="user", is_active=True).order_by('full_name')
        users_data = [
            {
                'id': user.id,
                'full_name': user.full_name,
                'email': user.email,
            } for user in users
        ]
        return JsonResponse(users_data, safe=False, status=200)


class UpdateUserDataAPI(APIView):
    def put(self, request):
        user_id = getattr(request, 'user_id', None)
        if not user_id:
            return JsonResponse({'error': 'Usuario no autenticado'}, status=401)

        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'Usuario no encontrado'}, status=404)

        data = request.data
        full_name = data.get('full_name')
        affiliation = data.get('affiliation')
        email = data.get('email')

        # Validar email duplicado si es distinto
        if email and email != user.email:
            if User.objects.filter(email=email).exists():
                return JsonResponse({'error': 'El email ya está registrado por otro usuario.'}, status=400)
            user.email = email

        # Actualizar campos básicos
        if full_name:
            user.full_name = full_name
        if affiliation:
            user.affiliation = affiliation

        user.save()

        return JsonResponse({
            'message': 'Datos actualizados correctamente.',
            'user': {
                'id': user.id,
                'full_name': user.full_name,
                'affiliation': user.affiliation,
                'email': user.email,
            }
        }, status=200)


class UpdateUserPasswordAPI(APIView):
    def put(self, request):
        user_id = getattr(request, 'user_id', None)
        if not user_id:
            return JsonResponse({'error': 'Usuario no autenticado'}, status=401)

        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'Usuario no encontrado'}, status=404)

        data = request.data
        current_password = data.get('current_password')
        new_password = data.get('new_password')
        confirm_password = data.get('confirm_password')

        # Validaciones 
        if not all([current_password, new_password, confirm_password]):
            return JsonResponse({'error': 'Todos los campos son obligatorios.'}, status=400)

        if not user.check_password(current_password):
            return JsonResponse({'error': 'La contraseña actual es incorrecta.'}, status=400)

        if new_password != confirm_password:
            return JsonResponse({'error': 'Las contraseñas nuevas no coinciden.'}, status=400)

        if current_password == new_password:
            return JsonResponse({'error': 'La nueva contraseña no puede ser igual a la actual.'}, status=400)

        # Actualizar contraseña
        user.set_password(new_password)
        user.save()

        return JsonResponse({'message': 'Contraseña actualizada correctamente.'}, status=200)

class GetSessionReviewersAPI(APIView):
    permission_classes = [IsConferenceChair]

    def get(self, request, session_id):
        invitation_subquery = ReviewerInvitation.objects.filter(
            user=OuterRef('pk'),
            session_id=session_id
        ).values('status')[:1]

        reviewers = User.objects.filter(
            role="user",
            deleted=False,
            is_active=True,
        ).annotate(
            invitation_status=Subquery(invitation_subquery)
        ).values('id', 'full_name', 'email', 'invitation_status')

        return Response(list(reviewers))
