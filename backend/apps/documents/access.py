"""Права на файл и документ = права на объект-владельца.

Модуль-владелец регистрирует проверки в AppConfig.ready():

    from apps.documents import access
    access.register("payment_request", can_view=lambda user, owner_id: ..., can_attach=lambda user, owner_id: ...)

Правила (проверяются на сервере при каждой выдаче):
- CEO видит все файлы своей компании (RLS уже ограничила компанию);
- конфиденциальный файл/документ видит только CEO (и политика RLS БД);
- файл с владельцем виден тому, кому can_view владельца вернул True; тип без регистрации закрыт;
- файл без владельца (ещё не прикреплён) видит только загрузивший.
"""
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class OwnerAccess:
    can_view: Callable
    can_attach: Callable


_registry: dict[str, OwnerAccess] = {}


def register(owner_type: str, can_view: Callable, can_attach: Callable | None = None) -> None:
    _registry[owner_type] = OwnerAccess(can_view, can_attach or can_view)


def unregister(owner_type: str) -> None:
    _registry.pop(owner_type, None)


def _owner_allows(user, owner_type: str, owner_id, attach: bool = False) -> bool:
    entry = _registry.get(owner_type)
    if entry is None or owner_id is None:
        return False
    return bool((entry.can_attach if attach else entry.can_view)(user, owner_id))


def can_view_owner(user, owner_type: str, owner_id) -> bool:
    """Видит ли роль сам объект-владелец (CEO — всё в своей компании; тип без регистрации закрыт)."""
    return user.role == "CEO" or _owner_allows(user, owner_type, owner_id)


def can_attach(user, owner_type: str, owner_id) -> bool:
    return user.role == "CEO" or _owner_allows(user, owner_type, owner_id, attach=True)


def can_view_document(user, document) -> bool:
    if user.role == "CEO":
        return True
    if document.is_confidential:
        return False
    if document.uploaded_by_id == user.pk:
        return True
    return any(_owner_allows(user, a.target_type, a.target_id) for a in document.allocations.all())


def can_view_file(user, file) -> bool:
    if user.role == "CEO":
        return True
    if file.is_confidential:
        return False
    if file.owner_type and file.owner_id:
        if _owner_allows(user, file.owner_type, file.owner_id):
            return True
    elif file.document_id is None:
        return file.uploaded_by_id == user.pk
    if file.document_id is not None:
        return can_view_document(user, file.document)
    return False
