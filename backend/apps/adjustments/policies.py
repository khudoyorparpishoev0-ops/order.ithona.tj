"""Права на корректировки (сервер). Запрашивают CEO, бухгалтер и кассир — только по своим операциям;
утверждает и отклоняет только CEO. Для остальных ролей раздел не существует."""
from apps.core.context import current_role

REQUESTER_ROLES = ("CEO", "ACCOUNTANT", "CASHIER")


def is_ceo() -> bool:
    return current_role() == "CEO"


def can_request() -> bool:
    return current_role() in REQUESTER_ROLES
