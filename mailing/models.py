# Grupo 3 (2026): registro de cada email que manda el sistema.
# Sirve para saber qué se mandó, a quién y si falló (y por qué), sin depender
# del panel del proveedor (Brevo u otro).
from django.db import models
from user.models import User


class EmailLog(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        SENT = 'sent', 'Enviado'
        FAILED = 'failed', 'Falló'

    # Para qué se mandó: 'account_appeal_response', y los que se agreguen después.
    kind = models.CharField(max_length=50, db_index=True)
    to_email = models.EmailField()
    # Usuario destinatario, si lo hay (null para emails a direcciones sueltas).
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='email_logs')
    subject = models.CharField(max_length=255)
    body = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.kind} a {self.to_email} ({self.get_status_display()})'
