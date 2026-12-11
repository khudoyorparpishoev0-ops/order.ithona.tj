"""Управление пользователями. Доступно только генеральному директору; каждое действие — в аудит."""
from django.contrib.auth.password_validation import validate_password
from django.db import transaction

from apps.audit import services as audit
from apps.core.api_errors import DomainError

from . import backends, mfa, sessions
from .models import Role, User


def _guard_target(actor: User, target: User) -> None:
    """Учётная запись директора через API не изменяется: единственный администратор не может
    заблокировать себя, сменить себе роль или сбросить себе второй фактор (для этого — recover_ceo_access)."""
    if target.pk == actor.pk or target.role == Role.CEO:
        raise DomainError("ceo_account_protected", "Учётная запись генерального директора так не изменяется", 409)


def _log(action: str, target: User, **data) -> None:
    audit.record(action, object_type="user", object_id=target.pk, data={"email": target.email, **data})


@transaction.atomic
def create_user(actor: User, *, email: str, password: str, role: str, full_name: str = "", language: str = "ru"):
    if role == Role.CEO:
        raise DomainError("ceo_role_not_assignable", "Роль генерального директора не назначается", 422)
    email = email.strip().lower()
    if backends.find_by_email(email) is not None:  # e-mail уникален во всей системе, RLS чужих не покажет
        raise DomainError("email_taken", "Пользователь с таким адресом уже существует", 409)
    validate_password(password)
    user = User.objects.create_user(
        email, password, company=actor.company, role=role, full_name=full_name, language=language,
        must_change_password=True,
    )
    _log("user.created", user, role=role)
    return user


@transaction.atomic
def set_active(actor: User, target: User, active: bool) -> User:
    _guard_target(actor, target)
    if target.is_active != active:
        target.is_active = active
        target.save(update_fields=["is_active"])
        if not active:
            sessions.end_all(target, "blocked")
        _log("user.unblocked" if active else "user.blocked", target)
    return target


@transaction.atomic
def change_role(actor: User, target: User, role: str) -> User:
    _guard_target(actor, target)
    if role == Role.CEO:
        raise DomainError("ceo_role_not_assignable", "Роль генерального директора не назначается", 422)
    if role not in Role.values:
        raise DomainError("validation_error", "Неизвестная роль", 422)
    old = target.role
    if old != role:
        target.role = role
        target.save(update_fields=["role"])
        sessions.end_all(target, "role_changed")  # новые права — только с нового входа
        _log("user.role_changed", target, old=old, new=role)
    return target


@transaction.atomic
def reset_mfa(actor: User, target: User) -> User:
    _guard_target(actor, target)
    mfa.reset(target)
    sessions.end_all(target, "mfa_reset")
    _log("user.mfa_reset", target)
    return target


@transaction.atomic
def set_password(actor: User, target: User, password: str) -> User:
    _guard_target(actor, target)
    validate_password(password, target)
    target.set_password(password)
    target.must_change_password = True
    target.save(update_fields=["password", "must_change_password"])
    sessions.end_all(target, "password_reset")
    _log("user.password_reset", target)
    return target


@transaction.atomic
def terminate_sessions(actor: User, target: User) -> int:
    if target.pk == actor.pk:
        raise DomainError("ceo_account_protected", "Свои сессии завершаются в разделе «Сессии»", 409)
    count = sessions.end_all(target, "terminated_by_ceo")
    _log("user.sessions_terminated", target, count=count)
    return count
