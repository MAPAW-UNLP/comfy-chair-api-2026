# Grupo 3 (2026): único punto por donde el sistema manda emails.
#
# El proveedor NO aparece en el código: lo define EMAIL_BACKEND y las variables
# EMAIL_* de settings.py. Hoy es el relay SMTP de Brevo; pasar a otro proveedor
# SMTP (Gmail, Mailgun, SendGrid...) es cambiar las variables de entorno, y pasar
# a la API HTTP de un proveedor es escribir un backend de Django (una clase que
# hereda de BaseEmailBackend) y apuntar EMAIL_BACKEND a ella. En ambos casos
# quien llama a send_email() no cambia.
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.utils import timezone

from .models import EmailLog

logger = logging.getLogger(__name__)


class EmailSendError(Exception):
    def __init__(self, log):
        super().__init__(f'No se pudo enviar el email {log.id} a {log.to_email}')
        self.log = log


def _render(template, context):
    text = render_to_string(f'emails/{template}.txt', context)
    try:
        html = render_to_string(f'emails/{template}.html', context)
    except TemplateDoesNotExist:
        html = None
    return text, html


def send_email(*, to, subject, template, context, kind, user=None):
    """Renderiza templates/emails/<template>.txt (y .html si existe), lo envía
    con el proveedor configurado y deja un EmailLog con el resultado.

    Devuelve el EmailLog enviado. Si el proveedor falla, el EmailLog queda en
    'failed' con el error y se lanza EmailSendError.
    """
    context = {'app_name': settings.APP_NAME, **context}
    text, html = _render(template, context)
    log = EmailLog.objects.create(kind=kind, to_email=to, user=user, subject=subject, body=text)

    message = EmailMultiAlternatives(
        subject=subject,
        body=text,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[to],
        reply_to=settings.EMAIL_REPLY_TO or None,
    )
    if html:
        message.attach_alternative(html, 'text/html')

    try:
        message.send(fail_silently=False)
    except Exception as error:  # cada proveedor/backend lanza sus propias excepciones
        logger.exception('Falló el envío del email %s (%s)', log.id, kind)
        log.status = EmailLog.Status.FAILED
        log.error = f'{type(error).__name__}: {error}'
        log.save(update_fields=['status', 'error'])
        raise EmailSendError(log) from error

    log.status = EmailLog.Status.SENT
    log.sent_at = timezone.now()
    log.save(update_fields=['status', 'sent_at'])
    return log
