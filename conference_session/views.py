from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotAuthenticated
from rest_framework.response import Response

from conference_session.models import Session
from conference_session.permissions import IsAdminOrConferenceChair
from conference_session.serializers import SessionDetailSerializer
from user.models import User
from conference.models import Conference

from article.models import Article
from article.serializers import ArticleSerializer
from user.access import IsConferenceChair
from article.views import _visible_articles


class SessionViewSet(viewsets.ModelViewSet):
    queryset = Session.objects.select_related('conference').prefetch_related('chairs', 'conference__chairs')
    serializer_class = SessionDetailSerializer
    permission_classes = [IsAdminOrConferenceChair]

    def _get_request_user(self, request):
        user_id = getattr(request, 'user_id', None)
        if not user_id:
            return None
        return User.objects.filter(pk=user_id).first()
    
    def get_permissions(self):
        if self.action == 'articles':
            self.chair_session_pk = True
            return [IsConferenceChair()]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()
        conference_id = self.request.query_params.get('conference_id')

        if conference_id:
            queryset = queryset.filter(conference_id=conference_id)

        return queryset

    @action(
        detail=False,
        methods=['get'],
        url_path='accessible'
    )
    def accessible(self, request):
        user = self._get_request_user(request)
        if user is None:
            raise NotAuthenticated("Usuario no autenticado.")

        conference_id = request.query_params.get('conference_id')
        if not conference_id:
            return Response(
                {"detail": "El parámetro conference_id es obligatorio."},
                status=status.HTTP_400_BAD_REQUEST
            )

        base_qs = super().get_queryset().filter(conference_id=conference_id)

        # Admin ve todas las sesiones de la conferencia
        if getattr(user, 'role', None) == 'admin':
            serializer = self.get_serializer(base_qs, many=True)
            return Response(serializer.data)

        # Chair de la conferencia ve todas las sesiones de esa conferencia
        is_conf_chair = Conference.objects.filter(pk=conference_id, chairs=user).exists()
        if is_conf_chair:
            serializer = self.get_serializer(base_qs, many=True)
            return Response(serializer.data)

        # Si no es admin ni chair de conferencia, solo las sesiones donde es chair asignado
        session_qs = base_qs.filter(chairs=user).distinct()
        serializer = self.get_serializer(session_qs, many=True)
        return Response(serializer.data)

    @action(
        detail=True,
        methods=['get'],
        url_path='articles'
    )
    def articles(self, request, pk=None):
        session = self.get_object()

        articles = _visible_articles(
            Article.objects.with_review_counts().filter(session=session), request
        )

        serializer = ArticleSerializer(articles, many=True)

        return Response(serializer.data)
