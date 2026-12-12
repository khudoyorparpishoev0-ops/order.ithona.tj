"""Чтение пользователей для других модулей. Секреты (пароль, TOTP, коды восстановления) не возвращаются."""
from collections.abc import Iterable
from uuid import UUID

from .models import User


def active_user_ids_by_role(company_id, roles: Iterable[str]) -> list[UUID]:
    """Идентификаторы активных пользователей компании с указанными ролями (например, получатели уведомлений)."""
    return list(
        User.objects.filter(company_id=company_id, role__in=list(roles), is_active=True)
        .order_by("id").values_list("id", flat=True)
    )


def active_ceo_id(company_id) -> UUID | None:
    """Единственный активный CEO компании (ограничение one_active_ceo) либо None."""
    ids = active_user_ids_by_role(company_id, ["CEO"])
    return ids[0] if ids else None


def users_brief(company_id, user_ids: Iterable) -> dict[UUID, dict]:
    """Несекретные поля для отображения: {id: {id, full_name, role, language, is_active}}."""
    rows = User.objects.filter(company_id=company_id, pk__in=list(user_ids)).values(
        "id", "full_name", "role", "language", "is_active")
    return {r["id"]: r for r in rows}
