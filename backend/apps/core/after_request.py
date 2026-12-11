"""Действия, которые должны сохраниться даже при откате транзакции запроса.

Пример: запись об отказе в доступе или о неудачном входе. Ответ с ошибкой откатывает транзакцию
запроса, поэтому такие записи откладываются и выполняются middleware после её завершения,
каждая в собственной транзакции. Вне запроса действие выполняется сразу.
"""
import contextvars
import logging

logger = logging.getLogger("fin.after_request")
_queue: contextvars.ContextVar[list | None] = contextvars.ContextVar("fin_after_request", default=None)


def begin():
    return _queue.set([])


def defer(fn) -> None:
    queue = _queue.get()
    if queue is None:
        _run(fn)
    else:
        queue.append(fn)


def flush(token) -> None:
    queue = _queue.get() or []
    _queue.reset(token)
    for fn in queue:
        _run(fn)


def _run(fn) -> None:
    try:
        fn()
    except Exception:  # сбой журналирования не должен ломать ответ клиенту
        logger.exception("after-request action failed")
