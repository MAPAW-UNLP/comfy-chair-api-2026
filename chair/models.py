from django.db import models
from django.contrib.auth import get_user_model
from conference_session.models import Session
from article.models import Article
from user.models import User
from django.utils import timezone
from datetime import timedelta

class ReviewAssignment(models.Model):
    reviewer = models.ForeignKey(
        'user.User',
        on_delete=models.CASCADE,
        related_name='assignment_reviews'
    )
    article = models.ForeignKey('article.Article', on_delete=models.CASCADE)
    reviewed = models.BooleanField(default=False)
    deleted = models.BooleanField(default=False)

    class Meta:
        unique_together = ('reviewer', 'article')


class ReviewerInvitation(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pendiente'),
        ('accepted', 'Aceptada'),
        ('rejected', 'Rechazada'),
        ('expired', 'Vencida'),
    ]

    session = models.ForeignKey(
        'conference_session.Session',
        on_delete=models.CASCADE,
        related_name='invitations'
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='received_invitations',
        null=True,
        blank=True
    )
    email = models.EmailField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    def save(self, *args, **kwargs):
        if not self.expires_at:
            self.expires_at = timezone.now() + timedelta(days=7)
        super().save(*args, **kwargs)