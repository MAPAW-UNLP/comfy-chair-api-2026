# Grupo 3 (2026): reclamos de usuarios deshabilitados.
from django.core import signing
from django.db import IntegrityError, transaction

from notification.models import Notification
from .models import AccountAppeal, User

# El login devuelve este token solo si el usuario puso bien su contraseña y está
# deshabilitado. El endpoint público lo exige: así nadie puede mandar reclamos a
# nombre de otro sabiendo solo su email, ni averiguar qué cuentas están
# deshabilitadas (el mismo criterio que ya sigue LoginAPI).
# Se firma con SECRET_KEY (django.core.signing): no hace falta tabla ni librería.
APPEAL_TOKEN_SALT = 'user.account-appeal'
APPEAL_TOKEN_MAX_AGE = 60 * 30  # 30 minutos para escribir el mensaje

MESSAGE_MIN_LENGTH = 10
MESSAGE_MAX_LENGTH = 2000


class AppealError(Exception):
    def __init__(self, message, code, status):
        super().__init__(message)
        self.code = code
        self.status = status


def make_appeal_token(user):
    return signing.dumps({'user_id': user.id}, salt=APPEAL_TOKEN_SALT)


def get_user_from_appeal_token(token):
    if not isinstance(token, str) or not token:
        raise AppealError('Solicitud inválida.', 'appeal_token_invalid', 400)
    try:
        data = signing.loads(token, salt=APPEAL_TOKEN_SALT, max_age=APPEAL_TOKEN_MAX_AGE)
    except signing.SignatureExpired:
        raise AppealError(
            'La solicitud expiró. Volvé a iniciar sesión para enviar el reclamo.', 'appeal_token_expired', 400
        )
    except signing.BadSignature:
        raise AppealError('Solicitud inválida.', 'appeal_token_invalid', 400)

    user = User.objects.filter(pk=data.get('user_id')).first()
    if user is None or user.is_active:
        raise AppealError('La cuenta no se encuentra deshabilitada.', 'account_not_disabled', 400)
    return user


def clean_message(message):
    message = message.strip() if isinstance(message, str) else ''
    if len(message) < MESSAGE_MIN_LENGTH:
        raise AppealError(
            f'El mensaje debe tener al menos {MESSAGE_MIN_LENGTH} caracteres.', 'invalid_message', 400
        )
    if len(message) > MESSAGE_MAX_LENGTH:
        raise AppealError(
            f'El mensaje no puede superar los {MESSAGE_MAX_LENGTH} caracteres.', 'invalid_message', 400
        )
    return message


def clean_reason(reason):
    if reason in (None, ''):
        return 'otro'
    if reason not in dict(AccountAppeal.REASONS):
        raise AppealError('Motivo inválido.', 'invalid_reason', 400)
    return reason


def _admins():
    return User.objects.filter(role='admin', is_active=True, deleted=False)


def create_appeal(user, message, reason='otro'):
    pending_error = AppealError(
        'Ya enviaste un reclamo. El administrador te responderá por correo.', 'appeal_pending', 409
    )
    if AccountAppeal.objects.filter(user=user, resolved_at__isnull=True).exists():
        raise pending_error

    try:
        with transaction.atomic():
            appeal = AccountAppeal.objects.create(user=user, reason=reason, message=message)
            Notification.objects.bulk_create([
                Notification(
                    user=admin,
                    related_user=user,
                    appeal=appeal,
                    title='Reclamo de cuenta deshabilitada',
                    message=(
                        f'{user.full_name} ({user.email}) escribió sobre su cuenta deshabilitada. '
                        f'Motivo: {appeal.get_reason_display()}. Mensaje: "{message}"'
                    ),
                    type='critical',
                )
                for admin in _admins()
            ])
    except IntegrityError:  # dos envíos simultáneos: la constraint frena el segundo
        raise pending_error
    return appeal
