"""Telegram — только каркас провайдера. Выключен, сетевых вызовов нет.

Правило (ТЗ §37): в Telegram уходит короткий текст без сумм, остатков и документов со ссылкой на платформу.
Включение (токен бота, идентификатор чата директора, адрес платформы) — отдельное решение директора;
секреты в репозиторий не попадают."""
from django.conf import settings

TEXTS = {
    "REQUEST_SUBMITTED": "Новая заявка ожидает утверждения.",
    "REQUEST_ADDITIONAL_REQUESTED": "Запрошено увеличение утверждённой суммы заявки.",
    "REQUEST_OVER_LIMIT": "Зарегистрирована оплата сверх утверждённой суммы.",
    "BUDGET_EXCEEDED": "Заявка превышает лимит бюджета проекта.",
    "BUDGET_WARNING": "Заявка приближает статью бюджета к лимиту.",
    "DOCUMENTS_TO_VERIFY": "Документы ожидают проверки.",
    "CASH_DISCREPANCY": "Расхождение при сверке кассы.",
    "TRANSFER_DISCREPANCY": "Расхождение при получении передачи денег.",
    "ADJUSTMENT_REQUESTED": "Корректировка ожидает утверждения.",
    "SECURITY_ACCESS_DENIED": "Зафиксирована попытка доступа к закрытому разделу.",
    "REPORT_EXPORTED": "Сотрудник выгрузил отчёт.",
}


def enabled() -> bool:
    return bool(getattr(settings, "NOTIFY_TELEGRAM_ENABLED", False))


def render(kind: str) -> str | None:
    """Текст для Telegram: фиксированная фраза без данных объекта и ссылка на платформу."""
    text = TEXTS.get(kind)
    if text is None:
        return None
    base = (getattr(settings, "PLATFORM_URL", "") or "").rstrip("/")
    tail = f": {base}/notifications" if base else "."
    return f"{text} Подробности — в IT-HONA FINANCE{tail}"


def enqueue(company_id, recipient_ids, kind) -> bool:
    """Точка подключения отправки. Пока провайдер выключен — ничего не делает и в сеть не выходит."""
    if not enabled():
        return False
    raise NotImplementedError("Отправка в Telegram не подключена: требуется решение директора и настройка бота")
