from rest_framework import serializers
from rest_framework.validators import UniqueValidator
from django.contrib.auth.hashers import make_password
from .models import AccountAppeal, User
from django.contrib.auth import authenticate

class UserSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(
        required=True,
        validators=[UniqueValidator(queryset=User.objects.all(), message="Email ya registrado.")]
    )

    class Meta:
        model = User
        fields = ["id", "full_name", "affiliation", "email", "password"]
        extra_kwargs = {"password": {"write_only": True}}

    def create(self, validated_data, role=None):
        validated_data["password"] = make_password(validated_data["password"])
        if role:
            validated_data["role"] = role  # Asigna el rol según el endpoint
        return super().create(validated_data)

class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate(self, data):
        email = data.get("email")
        password = data.get("password")

        user = authenticate(request=self.context.get("request"), email=email, password=password)

        if not user:
            raise serializers.ValidationError({"error": "Email o contraseña incorrecto."})

        data["user"] = user
        return data


# Grupo 3 (2026): datos del reclamo que ve el admin dentro de la notificación.
class AccountAppealSerializer(serializers.ModelSerializer):
    user_id = serializers.IntegerField(source='user.id', read_only=True)
    user_email = serializers.EmailField(source='user.email', read_only=True)
    user_full_name = serializers.CharField(source='user.full_name', read_only=True)
    user_is_active = serializers.BooleanField(source='user.is_active', read_only=True)
    reason_label = serializers.CharField(source='get_reason_display', read_only=True)

    class Meta:
        model = AccountAppeal
        fields = [
            'id', 'user_id', 'user_email', 'user_full_name', 'user_is_active',
            'reason', 'reason_label', 'message', 'created_at', 'resolved_at', 'response', 'response_sent_at',
        ]
        read_only_fields = fields
