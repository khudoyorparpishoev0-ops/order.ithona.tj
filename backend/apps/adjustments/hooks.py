"""Обработчики владельца объекта для сторно по корректировке.

Модуль, проводки которого имеют собственные производные показатели (заявка: «оплачено», «признано», резерв,
занятость бюджета), регистрирует обработчик для своего `source_type`. Корректировка проводки с этим
`source_type` вызывает обработчик в ТОЙ ЖЕ транзакции, что и утверждение, сторно и корректирующая проводка:

    register_reversal_handler("payment_request", before=fn_before, after=fn_after)

before(*, company_id, actor_id, adjustment, entry) -> None
    Вызывается ДО блокировки денежных счетов и строки корректировки. Здесь владелец захватывает свои блокировки
    в порядке канона §1.5 (payment_request → budget) и может отказать, бросив исключение (например,
    apps.adjustments.exceptions.NotAdjustable) — тогда ничего не проводится.

after(*, company_id, actor_id, adjustment, entry, reversal, correction) -> None
    Вызывается после сторно (`reversal`) и корректирующей проводки (`correction`, None для чистого сторно),
    до перевода корректировки в POSTED. Владелец пересчитывает свои показатели. Любое исключение откатывает
    утверждение, сторно и корректирующую проводку целиком.

Обработчик не отменяет запреты `ledger.hooks.register_reversal_guard`: пока владелец держит запрет на свой
`source_type`, корректировка отклоняется раньше. Владелец снимает запрет, когда регистрирует обработчик.
"""
_handlers: dict[str, tuple] = {}


def register_reversal_handler(source_type: str, *, after, before=None) -> None:
    if not source_type:
        raise ValueError("source_type обязателен")
    _handlers[source_type] = (before, after)


def unregister_reversal_handler(source_type: str) -> None:
    """Для тестов."""
    _handlers.pop(source_type, None)


def has_handler(source_type: str) -> bool:
    return source_type in _handlers


def run_before(*, company_id, actor_id, adjustment, entry) -> None:
    handler = _handlers.get(entry.source_type or "")
    if handler and handler[0]:
        handler[0](company_id=company_id, actor_id=actor_id, adjustment=adjustment, entry=entry)


def run_after(*, company_id, actor_id, adjustment, entry, reversal, correction) -> None:
    handler = _handlers.get(entry.source_type or "")
    if handler:
        handler[1](company_id=company_id, actor_id=actor_id, adjustment=adjustment, entry=entry,
                   reversal=reversal, correction=correction)
