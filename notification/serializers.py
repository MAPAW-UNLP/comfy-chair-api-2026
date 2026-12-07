from rest_framework import serializers
from user.serializers import AccountAppealSerializer
from .models import Notification

class NotificationSerializer(serializers.ModelSerializer):
    # Grupo 3 (2026): el reclamo va anidado para que el panel del admin pueda
    # mostrar el mensaje y el email sin otro request (null en el resto).
    appeal = AccountAppealSerializer(read_only=True)

    class Meta:
        model = Notification
        fields = '__all__'
