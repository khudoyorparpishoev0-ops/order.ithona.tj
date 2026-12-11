"""Аутентификация при включённой RLS на identity_user.

До входа контекста компании нет, поэтому обычный запрос к таблице пользователей ничего не вернёт.
Пользователь ищется узким путём — функциями БД fin_auth_user_by_email / fin_auth_user_by_id
(SECURITY DEFINER): только точное совпадение, без перечисления пользователей.
"""
from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.hashers import make_password

from .models import User


def find_by_email(email: str) -> User | None:
    rows = list(User.objects.raw("SELECT * FROM fin_auth_user_by_email(%s)", [(email or "").strip().lower()]))
    return rows[0] if rows else None


def find_by_id(user_id) -> User | None:
    rows = list(User.objects.raw("SELECT * FROM fin_auth_user_by_id(%s)", [str(user_id)]))
    return rows[0] if rows else None


class FinBackend(BaseBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or password is None:
            return None
        user = find_by_email(username)
        if user is None:
            make_password(password)  # выравнивание времени ответа: нет пользователя ≈ неверный пароль
            return None
        if user.check_password(password) and user.is_active:
            return user
        return None

    def get_user(self, user_id):
        try:
            user = find_by_id(user_id)
        except (ValueError, TypeError):
            return None
        return user if user is not None and user.is_active else None
