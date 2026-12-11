"""Главная книга: единственная точка записи проводок (канон §1.3, §1.4).

Все функции вызываются внутри транзакции вызывающей команды. Денежные суммы — только Decimal.
"""
import datetime as dt
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, fields
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit import services as audit
from apps.core.context import current_role
from apps.core.numbering import next_number

from . import hooks
from .chart import BUDGET_ITEMS, CONFIDENTIAL_CODES, REQUIRED_ANALYTICS
from .exceptions import (
    AlreadyReversed,
    IdempotencyConflict,
    InvalidLine,
    LedgerError,
    MissingAnalytics,
    OpeningSourceConflict,
    PeriodClosed,
    ReversalNotAllowed,
    UnbalancedEntry,
    UnknownAccount,
    UnknownOperationType,
)
from .models import (
    Account,
    DocConfirmation,
    EntryLine,
    EntryStatus,
    FiscalPeriod,
    JournalEntry,
    OpeningMode,
    OpeningSource,
    PeriodStatus,
    PeriodType,
    Side,
)
from .operation_types import OPERATION_TYPES, REVERSIBLE_WITHOUT_ADJUSTMENT

CENT = Decimal("0.01")
RATE_Q = Decimal("0.00000001")
BASE_CURRENCY = "TJS"
HISTORICAL_YEAR = 2026
OPENING_SOURCE_TYPE = "opening_balance"
ANALYTIC_FIELDS = (
    "money_account_id", "employee_id", "counterparty_id", "project_id", "budget_item", "expense_category_id",
    "payment_request_id", "loan_id",
)


def business_today() -> dt.date:
    return timezone.now().astimezone(ZoneInfo(settings.BUSINESS_TIME_ZONE)).date()


def money(value) -> Decimal:
    """Приводит к Decimal с двумя знаками; float запрещён."""
    if isinstance(value, float):
        raise InvalidLine("float запрещён для денежных сумм")
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    if not value.is_finite():
        raise InvalidLine("Недопустимая сумма")
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Line:
    account: str
    side: Literal["DEBIT", "CREDIT"]
    amount: Decimal
    currency: str = BASE_CURRENCY
    amount_base: Decimal | None = None
    fx_rate: Decimal | None = None
    fx_rate_source: str | None = None
    fx_rate_date: dt.date | None = None
    money_account_id: UUID | None = None
    employee_id: UUID | None = None
    counterparty_id: UUID | None = None
    project_id: UUID | None = None
    budget_item: str | None = None
    expense_category_id: UUID | None = None
    payment_request_id: UUID | None = None
    loan_id: UUID | None = None


def _normalize(line: Line) -> Line:
    if line.side not in Side.values:
        raise InvalidLine(f"Недопустимая сторона: {line.side}")
    for f in ("amount", "amount_base", "fx_rate"):
        if isinstance(getattr(line, f), float):
            raise InvalidLine("float запрещён для денежных сумм")
    amount = money(line.amount)
    if amount != Decimal(str(line.amount)):
        raise InvalidLine("Сумма содержит более двух знаков после запятой")
    if amount < 0:
        raise InvalidLine("Сумма строки не может быть отрицательной")
    currency = (line.currency or BASE_CURRENCY).upper()
    rate = None if line.fx_rate is None else Decimal(str(line.fx_rate))
    base = None if line.amount_base is None else money(line.amount_base)
    if currency == BASE_CURRENCY:
        if rate is not None and rate != 1:
            raise InvalidLine("Курс базовой валюты должен быть равен 1")
        rate = Decimal("1")
        if base is not None and base != amount:
            raise InvalidLine("Для TJS amount_base должен совпадать с amount")
        base = amount
    else:
        if base is None:
            if rate is None:
                raise InvalidLine("Для валютной строки нужен курс или эквивалент в TJS")
            base = (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        if rate is None:
            rate = (base / amount).quantize(RATE_Q, rounding=ROUND_HALF_UP) if amount else Decimal("1")
        if rate <= 0:
            raise InvalidLine("Курс должен быть положительным")
    if base < 0:
        raise InvalidLine("Эквивалент не может быть отрицательным")
    if amount == 0 and base == 0:
        raise InvalidLine("Пустая строка проводки")
    if line.budget_item and line.budget_item not in BUDGET_ITEMS:
        raise InvalidLine(f"Неизвестная статья бюджета: {line.budget_item}")
    return Line(
        account=str(line.account), side=line.side, amount=amount, currency=currency, amount_base=base, fx_rate=rate,
        fx_rate_source=line.fx_rate_source or "", fx_rate_date=line.fx_rate_date,
        **{f: getattr(line, f) for f in ANALYTIC_FIELDS},
    )


def _fingerprint(operation_type, entry_date, fact_date, lines, extra=None) -> str:
    body = {
        "op": operation_type, "date": str(entry_date), "fact": str(fact_date or ""), "extra": extra or "",
        "lines": [{f.name: str(getattr(ln, f.name) if getattr(ln, f.name) is not None else "") for f in fields(Line)}
                  for ln in lines],
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def is_period_closed(company_id, on_date, money_account_ids=()) -> bool:
    scope = Q(money_account_id__isnull=True)
    if money_account_ids:
        scope |= Q(money_account_id__in=list(money_account_ids))
    return FiscalPeriod.unscoped.filter(
        scope, company_id=company_id, status=PeriodStatus.CLOSED, start_date__lte=on_date, end_date__gte=on_date
    ).exists()


def _existing(company_id, idempotency_key):
    return JournalEntry.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key).first()


@transaction.atomic
def post_entry(*, company_id: UUID, actor_id: UUID, operation_type: str, entry_date: dt.date,
               lines: Sequence[Line], idempotency_key: str, description: str = "", fact_date: dt.date | None = None,
               source_type: str = "", source_id: UUID | None = None, approved_by_id: UUID | None = None,
               adjustment_id: UUID | None = None, is_historical: bool = False,
               doc_confirmation: str = "NOT_APPLICABLE", import_batch_id: UUID | None = None,
               allow_negative_balance: bool = False, _reversal_of: JournalEntry | None = None) -> JournalEntry:
    if not connection.in_atomic_block:  # pragma: no cover — защитная проверка
        raise LedgerError("post_entry вызывается только внутри транзакции")
    if not idempotency_key:
        raise LedgerError("Не задан ключ идемпотентности")
    if operation_type not in OPERATION_TYPES:
        raise UnknownOperationType(f"Неизвестный тип операции: {operation_type}")
    if doc_confirmation not in DocConfirmation.values:
        raise LedgerError(f"Недопустимое значение doc_confirmation: {doc_confirmation}")
    if allow_negative_balance and adjustment_id is None:
        raise LedgerError("Отрицательный остаток допустим только по утверждённой корректировке")
    norm = [_normalize(ln) for ln in lines]
    fingerprint = _fingerprint(operation_type, entry_date, fact_date, norm,
                               extra=str(_reversal_of.pk) if _reversal_of else "")

    # 1. Идемпотентность
    found = _existing(company_id, idempotency_key)
    if found is not None:
        if found.fingerprint != fingerprint:
            raise IdempotencyConflict("Ключ идемпотентности уже использован с другим содержимым")
        return found

    # 2. Проверки
    if len(norm) < 2:
        raise UnbalancedEntry("Проводка должна содержать минимум две строки")
    accounts = {a.code: a for a in Account.unscoped.filter(company_id=company_id, code__in={ln.account for ln in norm})}
    for ln in norm:
        if ln.account not in accounts:
            raise UnknownAccount(f"Счёт {ln.account} не найден")
        missing = [f for f in REQUIRED_ANALYTICS.get(ln.account, ()) if not getattr(ln, f)]
        if missing:
            raise MissingAnalytics(f"Счёт {ln.account}: не заданы аналитики {', '.join(missing)}",
                                   details={"account": ln.account, "missing": missing})
    debit = sum((ln.amount_base for ln in norm if ln.side == Side.DEBIT), Decimal("0"))
    credit = sum((ln.amount_base for ln in norm if ln.side == Side.CREDIT), Decimal("0"))
    if debit != credit:
        raise UnbalancedEntry("Дебет не равен кредиту в базовой валюте")
    currencies = {ln.currency for ln in norm}
    if len(currencies) == 1 and currencies != {BASE_CURRENCY}:
        d = sum((ln.amount for ln in norm if ln.side == Side.DEBIT), Decimal("0"))
        c = sum((ln.amount for ln in norm if ln.side == Side.CREDIT), Decimal("0"))
        if d != c:
            raise UnbalancedEntry("Одновалютная проводка не сбалансирована в валюте")
    if is_historical and entry_date.year != HISTORICAL_YEAR:
        raise LedgerError("Историческая проводка должна относиться к 2026 году")
    money_ids = {ln.money_account_id for ln in norm if ln.money_account_id}
    if is_period_closed(company_id, entry_date, money_ids):
        raise PeriodClosed("Период закрыт")

    # 3. Блокировка денежных счетов (до нумератора и аудита — единый порядок блокировок), затем запись
    if money_ids:
        hooks.run_lock_hooks(company_id, money_ids)
    confidential = any(ln.account in CONFIDENTIAL_CODES for ln in norm)
    try:
        with transaction.atomic():
            entry = JournalEntry.unscoped.create(
                company_id=company_id, number=next_number("journal_entry", entry_date.year, company_id),
                fiscal_year=entry_date.year, entry_date=entry_date, fact_date=fact_date,
                operation_type=operation_type, status=EntryStatus.POSTED, reversal_of=_reversal_of,
                source_type=source_type, source_id=source_id, idempotency_key=idempotency_key,
                fingerprint=fingerprint, description=description, created_by_id=actor_id,
                approved_by_id=approved_by_id, adjustment_id=adjustment_id, is_confidential=confidential,
                is_historical=is_historical, doc_confirmation=doc_confirmation, import_batch_id=import_batch_id,
            )
    except IntegrityError as exc:
        if "ledger_entry_idem_unique" not in str(exc):
            raise
        # Ключ занят проводкой, невидимой в текущем контексте (другая сессия или скрытая строка).
        raise IdempotencyConflict("Ключ идемпотентности уже использован") from exc
    rows = EntryLine.unscoped.bulk_create([
        EntryLine(
            company_id=company_id, entry=entry, line_no=i, account=accounts[ln.account], account_code=ln.account,
            side=ln.side, currency=ln.currency, amount=ln.amount, fx_rate=ln.fx_rate,
            fx_rate_source=ln.fx_rate_source, fx_rate_date=ln.fx_rate_date, amount_base=ln.amount_base,
            entry_date=entry_date, is_confidential=confidential, budget_item=ln.budget_item or "",
            **{f: getattr(ln, f) for f in ANALYTIC_FIELDS if f != "budget_item"},
        )
        for i, ln in enumerate(norm, start=1)
    ])
    # Отложенный триггер баланса проверяется немедленно, а не в конце внешней транзакции.
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ledger_entry_line_balance, ledger_journal_entry_balance IMMEDIATE")
        cur.execute("SET CONSTRAINTS ledger_entry_line_balance, ledger_journal_entry_balance DEFERRED")

    # 4. Остатки денежных счетов (хук владельца — treasury): проверка и обновление под блокировкой
    hooks.run_money_hooks(company_id, rows, entry, allow_negative_balance)

    audit.record("ledger.entry_posted", company_id=company_id, actor_id=actor_id, object_type="journal_entry",
                 object_id=str(entry.pk),
                 data={"operation_type": operation_type, "number": entry.number, "year": entry.fiscal_year,
                       "confidential": confidential})
    return entry


@transaction.atomic
def reverse_entry(*, company_id: UUID, actor_id: UUID, entry_id: UUID, adjustment_id: UUID | None,
                  idempotency_key: str, entry_date: dt.date | None = None, reason: str,
                  allow_negative_balance: bool = False) -> JournalEntry:
    if not reason or not reason.strip():
        raise ReversalNotAllowed("Не указана причина сторно")
    found = _existing(company_id, idempotency_key)
    if found is not None:
        if found.reversal_of_id != entry_id:
            raise IdempotencyConflict("Ключ идемпотентности уже использован с другим содержимым")
        return found
    original = JournalEntry.unscoped.select_for_update().filter(company_id=company_id, pk=entry_id).first()
    if original is None:
        raise LedgerError("Проводка не найдена")
    if original.status == EntryStatus.REVERSED:
        raise AlreadyReversed("Проводка уже сторнирована")
    if original.operation_type == "REVERSAL":
        raise ReversalNotAllowed("Сторнирующая проводка не сторнируется")
    if adjustment_id is None and original.operation_type not in REVERSIBLE_WITHOUT_ADJUSTMENT:
        raise ReversalNotAllowed("Сторно возможно только по утверждённой корректировке")
    mirrored = [
        Line(
            account=ln.account_code, side=Side.CREDIT if ln.side == Side.DEBIT else Side.DEBIT, amount=ln.amount,
            currency=ln.currency, amount_base=ln.amount_base, fx_rate=ln.fx_rate,
            fx_rate_source=ln.fx_rate_source or None, fx_rate_date=ln.fx_rate_date,
            budget_item=ln.budget_item or None,
            **{f: getattr(ln, f) for f in ANALYTIC_FIELDS if f != "budget_item"},
        )
        for ln in EntryLine.unscoped.filter(company_id=company_id, entry=original).order_by("line_no")
    ]
    reversal = post_entry(
        company_id=company_id, actor_id=actor_id, operation_type="REVERSAL",
        entry_date=entry_date or business_today(), lines=mirrored, idempotency_key=idempotency_key,
        description=reason, fact_date=original.fact_date, source_type=original.source_type,
        source_id=original.source_id, adjustment_id=adjustment_id, is_historical=original.is_historical,
        doc_confirmation=original.doc_confirmation, import_batch_id=original.import_batch_id,
        allow_negative_balance=allow_negative_balance, _reversal_of=original,
    )
    original.status = EntryStatus.REVERSED
    original.reversed_by = reversal
    original.save(update_fields=["status", "reversed_by"])
    audit.record("ledger.entry_reversed", company_id=company_id, actor_id=actor_id, object_type="journal_entry",
                 object_id=str(original.pk), data={"reversal_id": str(reversal.pk), "reason": reason,
                                                   "adjustment_id": str(adjustment_id or "")})
    return reversal


# ---------------------------------------------------------------- периоды

def _require_ceo():
    if current_role() != "CEO":
        raise LedgerError("Действие доступно только генеральному директору")


def _period(company_id, period_type, start_date, end_date, money_account_id):
    if period_type not in PeriodType.values:
        raise LedgerError("Недопустимый тип периода")
    if money_account_id is not None and period_type != PeriodType.DAY:
        raise LedgerError("Счёт указывается только для закрытия дня")
    return FiscalPeriod.unscoped.select_for_update().filter(
        company_id=company_id, period_type=period_type, start_date=start_date, money_account_id=money_account_id
    ).first()


@transaction.atomic
def close_period(*, company_id, actor_id, period_type, start_date, end_date, money_account_id=None) -> FiscalPeriod:
    """Закрывает период. Месяц и год — только CEO; день кассы закрывает сверка (treasury)."""
    if period_type != PeriodType.DAY:
        _require_ceo()
    period = _period(company_id, period_type, start_date, end_date, money_account_id)
    if period is None:
        period = FiscalPeriod(company_id=company_id, period_type=period_type, start_date=start_date,
                              end_date=end_date, money_account_id=money_account_id)
    elif period.status == PeriodStatus.CLOSED:
        return period
    period.end_date = end_date
    period.status = PeriodStatus.CLOSED
    period.closed_by_id = actor_id
    period.closed_at = timezone.now()
    period.save()
    audit.record("ledger.period_closed", company_id=company_id, actor_id=actor_id, object_type="fiscal_period",
                 object_id=str(period.pk), data={"type": period_type, "start": str(start_date), "end": str(end_date)})
    return period


@transaction.atomic
def reopen_period(*, company_id, actor_id, period_id, reason) -> FiscalPeriod:
    """Повторное открытие — только CEO, с обязательной причиной (канон, ТЗ §27)."""
    _require_ceo()
    if not reason or not reason.strip():
        raise LedgerError("Не указана причина повторного открытия")
    period = FiscalPeriod.unscoped.select_for_update().filter(company_id=company_id, pk=period_id).first()
    if period is None:
        raise LedgerError("Период не найден")
    if period.status != PeriodStatus.CLOSED:
        raise LedgerError("Период не закрыт")
    period.status = PeriodStatus.REOPENED
    period.reopened_by_id = actor_id
    period.reopened_at = timezone.now()
    period.reopen_reason = reason
    period.save()
    audit.record("ledger.period_reopened", company_id=company_id, actor_id=actor_id, object_type="fiscal_period",
                 object_id=str(period.pk), data={"reason": reason})
    return period


# ---------------------------------------------------------------- начальные остатки

@transaction.atomic
def post_opening_provisional(*, company_id, actor_id, entry_date, lines: Sequence[Line], idempotency_key,
                             scope_id: UUID) -> JournalEntry:
    """Временный начальный остаток пилота по одному объекту учёта (`scope_id`: денежный счёт, контрагент…).

    Единственный источник остатков (канон §9.3): запрещён при историческом источнике; повторный ввод по тому же
    объекту возможен только после сторно действующей проводки.
    """
    _require_ceo()
    found = _existing(company_id, idempotency_key)
    source = OpeningSource.unscoped.select_for_update().filter(company_id=company_id).first()
    if source is None:
        try:
            with transaction.atomic():
                source = OpeningSource.unscoped.create(company_id=company_id, mode=OpeningMode.PROVISIONAL)
        except IntegrityError:
            source = OpeningSource.unscoped.select_for_update().get(company_id=company_id)
    if source.mode != OpeningMode.PROVISIONAL:
        raise OpeningSourceConflict("Начальные остатки уже определены другим источником")
    if found is None and JournalEntry.unscoped.filter(
        company_id=company_id, operation_type="OPENING_PROVISIONAL", status=EntryStatus.POSTED,
        source_type=OPENING_SOURCE_TYPE, source_id=scope_id,
    ).exists():
        raise OpeningSourceConflict("Временный начальный остаток по этому объекту уже введён; замена — через сторно")
    return post_entry(company_id=company_id, actor_id=actor_id, operation_type="OPENING_PROVISIONAL",
                      entry_date=entry_date, lines=lines, idempotency_key=idempotency_key,
                      description="Временный начальный остаток", approved_by_id=actor_id,
                      source_type=OPENING_SOURCE_TYPE, source_id=scope_id)
