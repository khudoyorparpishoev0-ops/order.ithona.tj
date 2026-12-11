from rest_framework import serializers

from apps.identity.models import LoginAttempt, Role, User, UserSession


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False)


class MeSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "full_name", "role", "language", "must_change_password"]


class CodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=12)


class VerifySerializer(serializers.Serializer):
    code = serializers.CharField(max_length=12, required=False)
    recovery_code = serializers.CharField(max_length=40, required=False)

    def validate(self, attrs):
        if bool(attrs.get("code")) == bool(attrs.get("recovery_code")):
            raise serializers.ValidationError("Укажите либо code, либо recovery_code")
        return attrs


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(trim_whitespace=False)
    new_password = serializers.CharField(trim_whitespace=False)


class SessionSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserSession
        fields = ["id", "ip", "user_agent", "created_at", "last_seen_at", "mfa_passed_at"]


class UserSerializer(serializers.ModelSerializer):
    mfa_enrolled = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "email", "full_name", "role", "language", "is_active", "must_change_password",
                  "mfa_enrolled", "last_login", "created_at"]

    def get_mfa_enrolled(self, obj) -> bool:
        totp = getattr(obj, "totp", None)
        return bool(totp and totp.confirmed_at)


class UserCreateSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False)
    role = serializers.ChoiceField(choices=Role.choices)
    full_name = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    language = serializers.ChoiceField(choices=["ru", "en", "tg"], required=False, default="ru")


class RoleSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Role.choices)


class PasswordSerializer(serializers.Serializer):
    password = serializers.CharField(trim_whitespace=False)


class LoginAttemptSerializer(serializers.ModelSerializer):
    class Meta:
        model = LoginAttempt
        fields = ["id", "user", "email", "stage", "success", "reason", "ip", "user_agent", "created_at"]
