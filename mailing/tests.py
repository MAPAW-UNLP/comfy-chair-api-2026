from smtplib import SMTPException
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings

from mailing.models import EmailLog
from mailing.services import EmailSendError, send_email
from user.models import User


@override_settings(
    APP_NAME='Comfy Chair',
    DEFAULT_FROM_EMAIL='Comfy Chair <no-reply@comfychair.test>',
    EMAIL_REPLY_TO=['soporte@comfychair.test'],
)
class SendEmailTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(
            email='ana@example.com', full_name='Ana', affiliation='UNLP', role='user'
        )

    def send(self):
        return send_email(
            to='ana@example.com',
            subject='Asunto',
            template='account_appeal_response',
            context={
                'name': 'Ana <b>',
                'response': 'Tu cuenta fue habilitada.',
                'reason': 'Otro',
                'message': 'Hola',
                'quoted_message': '> Hola',
            },
            kind='account_appeal_response',
            user=self.user,
        )

    def test_sends_text_and_html_with_configured_sender(self):
        log = self.send()

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.from_email, 'Comfy Chair <no-reply@comfychair.test>')
        self.assertEqual(message.reply_to, ['soporte@comfychair.test'])
        self.assertEqual(message.to, ['ana@example.com'])
        self.assertIn('Hola Ana <b>,', message.body)  # el texto plano no se escapa
        html, mimetype = message.alternatives[0]
        self.assertEqual(mimetype, 'text/html')
        self.assertIn('Ana &lt;b&gt;', html)  # el HTML sí
        self.assertIn('Comfy Chair', html)

        self.assertEqual(log.status, EmailLog.Status.SENT)
        self.assertIsNotNone(log.sent_at)
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.body, message.body)

    def test_provider_failure_is_logged_and_raised(self):
        with mock.patch('mailing.services.EmailMultiAlternatives.send', side_effect=SMTPException('535 auth')):
            with self.assertRaises(EmailSendError) as context:
                self.send()

        log = context.exception.log
        log.refresh_from_db()
        self.assertEqual(log.status, EmailLog.Status.FAILED)
        self.assertIn('535 auth', log.error)
        self.assertIsNone(log.sent_at)

    @override_settings(EMAIL_REPLY_TO=[])
    def test_reply_to_is_optional(self):
        self.send()
        self.assertEqual(mail.outbox[0].reply_to, [])
