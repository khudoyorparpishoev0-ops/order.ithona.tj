"""Контекст запроса: компания, пользователь, роль. Источник — сессия, а не аргументы клиента."""
import contextvars
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class RequestContext:
    company_id: UUID | None = None
    user_id: UUID | None = None
    role: str | None = None


_EMPTY = RequestContext()
_ctx: contextvars.ContextVar[RequestContext] = contextvars.ContextVar("fin_ctx", default=_EMPTY)


def get_context() -> RequestContext:
    return _ctx.get()


def current_company_id() -> UUID | None:
    return _ctx.get().company_id


def current_user_id() -> UUID | None:
    return _ctx.get().user_id


def current_role() -> str | None:
    return _ctx.get().role


@contextmanager
def company_context(company_id, user_id=None, role=None):
    """Только Python-контекст (менеджеры моделей). Для уровня БД используйте core.rls.rls_context."""
    token = _ctx.set(RequestContext(_as_uuid(company_id), _as_uuid(user_id), role))
    try:
        yield
    finally:
        _ctx.reset(token)


def _as_uuid(value):
    if value is None or isinstance(value, UUID):
        return value
    if hasattr(value, "pk"):
        return value.pk
    return UUID(str(value))
