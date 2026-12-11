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
