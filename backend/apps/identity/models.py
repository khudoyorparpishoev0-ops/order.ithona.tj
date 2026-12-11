from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models

from apps.core.models import Company, UUIDModel


class Role(models.TextChoices):
    CEO = "CEO", "Генеральный директор"
    CASHIER = "CASHIER", "Офисный кассир"
    ACCOUNTANT = "ACCOUNTANT", "Бухгалтер"
    CHIEF_ENGINEER = "CHIEF_ENGINEER", "Главный инженер"
    REQUESTER = "REQUESTER", "Заявитель"


class UserManager(BaseUserManager):
    def create_user(self, email, password, *, company, role, full_name="", **extra):
        if role not in Role.values:
            raise ValueError(f"Неизвестная роль: {role}")
        user = self.model(
            email=self.normalize_email(email).lower(), company=company, role=role, full_name=full_name, **extra
        )
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractBaseUser, UUIDModel):
    """Индивидуальная учётная запись. Суперпользователей и скрытых администраторов нет."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="users")
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=255, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices)
    is_active = models.BooleanField(default=True)
    language = models.CharField(max_length=2, default="ru", choices=[("ru", "ru"), ("en", "en"), ("tg", "tg")])
    created_at = models.DateTimeField(auto_now_add=True)
    must_change_password = models.BooleanField(default=False)
    # Период охлаждения после аварийного восстановления доступа: чувствительные команды запрещены.
    sensitive_locked_until = models.DateTimeField(null=True, blank=True)
    last_recovery_at = models.DateTimeField(null=True, blank=True)

    objects = UserManager()
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        db_table = "identity_user"
        constraints = [
            models.CheckConstraint(condition=models.Q(role__in=Role.values), name="user_role_valid"),
            # Единственный администратор: в компании не более одного активного CEO.
            models.UniqueConstraint(
                fields=["company"], condition=models.Q(role="CEO", is_active=True), name="one_active_ceo"
            ),
        ]

    def __str__(self):
        return self.email

    @property
    def is_ceo(self) -> bool:
        return self.role == Role.CEO


class TOTPDevice(UUIDModel):
    """Второй фактор (TOTP). Секрет хранится только в зашифрованном виде (ключ — из окружения)."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="totp")
    secret_encrypted = models.TextField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_counter = models.BigIntegerField(default=0)  # защита от повторного использования кода
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "identity_totp_device"

    def __str__(self):
        return f"totp:{self.user_id}"


class RecoveryCode(UUIDModel):
    """Одноразовый резервный код. Хранится только HMAC-хеш."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="recovery_codes")
    code_hash = models.CharField(max_length=64, unique=True)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "identity_recovery_code"

    def __str__(self):
        return f"recovery:{self.user_id}"


class UserSession(UUIDModel):
    """Учёт сессий: список, принудительное завершение, тайм-аут бездействия. Ключ сессии — только хеш."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sessions")
    key_hash = models.CharField(max_length=64, unique=True)
    ip = models.GenericIPAddressField(null=True)
    user_agent = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField()
    mfa_passed_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=32, blank=True)

    class Meta:
        db_table = "identity_user_session"
        indexes = [models.Index(fields=["user", "ended_at"])]

    def __str__(self):
        return f"session:{self.user_id}"


class LoginAttempt(UUIDModel):
    """Журнал входов: успех и отказ, IP, устройство. Только вставка."""

    class Stage(models.TextChoices):
        PASSWORD = "PASSWORD", "Пароль"
        MFA = "MFA", "Второй фактор"

    user = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="login_attempts")
    email = models.CharField(max_length=254, blank=True)
    stage = models.CharField(max_length=10, choices=Stage.choices)
    success = models.BooleanField()
    reason = models.CharField(max_length=40, blank=True)
    ip = models.GenericIPAddressField(null=True)
    user_agent = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "identity_login_attempt"
        indexes = [models.Index(fields=["user", "created_at"]), models.Index(fields=["created_at"])]

    def __str__(self):
        return f"{self.email}:{self.stage}:{self.success}"
