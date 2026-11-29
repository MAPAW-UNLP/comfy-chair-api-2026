from django.db import models
from django.contrib.auth.models import AbstractUser

class User(AbstractUser):
    ROLES = (
        ("user", "User"), #valor_en_bd, etiqueta_visible
        ("admin", "Admin"),
    )
    full_name = models.CharField(max_length=150)
    affiliation = models.CharField(max_length=150)
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=ROLES)
    deleted = models.BooleanField(default=False)

    username = None  # Eliminamos el username

    USERNAME_FIELD = "email"  #identificador único
    REQUIRED_FIELDS = ["full_name", "affiliation"]

    def __str__(self):
        return f"{self.affiliation} ({self.email})"

    class Meta:
        verbose_name_plural = "user"


# Grupo 3 (2026)
class ChairReplacementRequest(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='chair_replacement_requests')
    session = models.ForeignKey(
        'conference_session.Session', on_delete=models.CASCADE, related_name='chair_replacement_requests'
    )
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)


# Grupo 3 (2026): motivo de cada deshabilitación. Vigente = enabled_at es null.
# Se guarda aparte de User para conservar el historial si se deshabilita más de una vez.
class UserDisableRecord(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='disable_records')
    reason = models.TextField(max_length=500)
    disabled_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    disabled_at = models.DateTimeField(auto_now_add=True)
    enabled_at = models.DateTimeField(null=True, blank=True)
    enabled_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ['-disabled_at', '-id']

    def __str__(self):
        return f"Deshabilitación de {self.user.email} ({'vigente' if self.enabled_at is None else 'cerrada'})"


# Grupo 3 (2026): reclamo de un usuario deshabilitado para que el admin revise su cuenta.
# Pendiente = resolved_at es null (mismo criterio que ChairReplacementRequest).
class AccountAppeal(models.Model):
    REASONS = (
        ('motivo', 'Conocer el motivo'),
        ('habilitacion', 'Solicitar la habilitación'),
        ('otro', 'Otro'),
    )
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='account_appeals')
    reason = models.CharField(max_length=20, choices=REASONS, default='otro')
    message = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # Respuesta del admin, enviada por email desde el sistema
    response = models.TextField(blank=True)
    response_sent_at = models.DateTimeField(null=True, blank=True)
    response_email = models.ForeignKey(
        'mailing.EmailLog', on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )

    class Meta:
        ordering = ['-created_at']
        constraints = [
            # Un solo reclamo pendiente por usuario, para evitar spam.
            models.UniqueConstraint(
                fields=['user'],
                condition=models.Q(resolved_at__isnull=True),
                name='one_pending_account_appeal_per_user',
            ),
        ]

    def __str__(self):
        return f"Reclamo de {self.user.email} ({'resuelto' if self.resolved_at else 'pendiente'})"
