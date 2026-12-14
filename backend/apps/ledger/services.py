"""Главная книга: единственная точка записи проводок (канон §1.3, §1.4).

Все функции вызываются внутри транзакции вызывающей команды. Денежные суммы — только Decimal.
"""
import contextvars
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
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.audit import services as audit
from apps.core.context import current_role
from apps.core.numbering import next_number

from . import hooks
from .chart import BUDGET_ITEMS, CONFIDENTIAL_CODES, REQUIRED_ANALYTICS
from .exceptions import (
    AlreadyReversed,
    BackupNotVerified,
    IdempotencyConflict,
    InvalidLine,
    LedgerError,
    MissingAnalytics,
    OpeningSourceConflict,
    PeriodCloseBlocked,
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
from .periods import CloseIssue, builtin_checks, period_bounds

CENT = Decimal("0.01")
RATE_Q = Decimal("0.00000001")
BASE_CURRENCY = "TJS"
HISTORICAL_YEAR = 2026
OPENING_SOURCE_TYPE = "opening_balance"
YEAR_SOURCE_TYPE = "fiscal_year"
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


def _period_lock(company_id, shared: bool) -> None:
    """Блокировка периодов компании до конца транзакции (A2-09). Проводка берёт её разделяемой — после блокировки
    своих денежных счетов; закрытие и переоткрытие периода — исключительной, предварительно заблокировав все счета
    компании с движением. Порядок «money_account → периоды» один для всех (канон §1.5: «прочие» — после счетов),
    поэтому взаимной блокировки нет."""
    fn = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    with connection.cursor() as cur:
        cur.execute(f"SELECT {fn}(hashtext(%s))", [f"ledger-period:{company_id}"])


def _lock_period_exclusive(company_id) -> None:
    ids = set(EntryLine.unscoped.filter(company_id=company_id, money_account_id__isnull=False)
              .values_list("money_account_id", flat=True).distinct())
    if ids:
        hooks.run_lock_hooks(company_id, ids)
    _period_lock(company_id, shared=False)


def is_period_closed(company_id, on_date, money_account_ids=()) -> bool:
    scope = Q(money_account_id__isnull=True)
    if money_account_ids:
        scope |= Q(money_account_id__in=list(money_account_ids))
    return FiscalPeriod.unscoped.filter(
        scope, company_id=company_id, status=PeriodStatus.CLOSED, start_date__lte=on_date, end_date__gte=on_date
    ).exists()


# Номера конфиденциальных проводок идут отдельным рядом (от CONFIDENTIAL_NUMBER_BASE): по номерам своих операций
# сотрудник не может вычислить, сколько скрытых операций директора было между ними (D-10, команда директора п. 5).
CONFIDENTIAL_NUMBER_BASE = 1_000_000_000


def _next_entry_number(company_id, year: int, confidential: bool) -> int:
    if confidential:
        return CONFIDENTIAL_NUMBER_BASE + next_number("journal_entry_confidential", year, company_id)
    return next_number("journal_entry", year, company_id)


def _existing(company_id, idempotency_key):
    return JournalEntry.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key).first()


@transaction.atomic
def post_entry(*, company_id: UUID, actor_id: UUID, operation_type: str, entry_date: dt.date,
               lines: Sequence[Line], idempotency_key: str, description: str = "", fact_date: dt.date | None = None,
               source_type: str = "", source_id: UUID | None = None, approved_by_id: UUID | None = None,
               adjustment_id: UUID | None = None, is_historical: bool = False,
               doc_confirmation: str = "NOT_APPLICABLE", import_batch_id: UUID | None = None,
               allow_negative_balance: bool = False, is_confidential: bool = False,
               _reversal_of: JournalEntry | None = None) -> JournalEntry:
    """`is_confidential=True` скрывает проводку целиком (строки, выборки, номер из отдельного ряда), даже если
    её счета не конфиденциальны — например, зарплата конфиденциального сотрудника. Признак только повышает
    скрытость: снять её с проводки по конфиденциальным счетам нельзя. Сторно наследует признак исходной."""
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
    if adjustment_id is not None:
        hooks.validate_adjustment(company_id, adjustment_id)
    if is_historical:
        _ensure_historical_allowed(company_id, sanctioned=adjustment_id is not None or _reversal_of is not None)
    money_ids = {ln.money_account_id for ln in norm if ln.money_account_id}
    # День кассы закрывает сверка фактического остатка; строка с amount = 0 (переоценка) его не меняет.
    day_scope = {ln.money_account_id for ln in norm if ln.money_account_id and ln.amount != 0}
    # Замена источника остатков (канон §9.3) проводит историю 2026 и сторно временных остатков датами 2026 года
    # даже в закрытые сверкой дни: иначе на 01.01.2027 были бы активны оба источника. Остатки статей при этом
    # обязаны совпасть до и после замены (контроль в switch_opening_source), операции 2027 не затрагиваются.
    # 3. Блокировка денежных счетов (до нумератора и аудита — единый порядок блокировок), затем общая блокировка
    # периодов компании и проверка закрытого периода под ней (A2-09): закрытие периода берёт ту же блокировку
    # исключительно, поэтому проводка не может «проскочить» в период, который закрывается в этот момент.
    if money_ids:
        hooks.run_lock_hooks(company_id, money_ids)
    _period_lock(company_id, shared=True)
    if not _year_closing.get() and not _switching.get() and is_period_closed(company_id, entry_date, day_scope):
        raise PeriodClosed("Период закрыт")
    # Закрывающая проводка года содержит полный финансовый результат — видна только директору.
    confidential = (bool(is_confidential) or any(ln.account in CONFIDENTIAL_CODES for ln in norm)
                    or operation_type == "YEAR_CLOSE"
                    or bool(_reversal_of and _reversal_of.is_confidential))  # сторно скрытой проводки тоже скрыто
    try:
        with transaction.atomic():
            entry = JournalEntry.unscoped.create(
                company_id=company_id, number=_next_entry_number(company_id, entry_date.year, confidential),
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
    # Проводка «запечатывается»: после этого БД отклоняет любые новые строки к ней (D-15).
    JournalEntry.unscoped.filter(company_id=company_id, pk=entry.pk).update(lines_sealed=True)
    entry.lines_sealed = True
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


def check_lines(company_id, lines: Sequence[Line]) -> list[Line]:
    """Проверка строк будущей проводки без записи (предпросмотр корректировки): нормализация, счета, аналитики,
    баланс. Возвращает нормализованные строки."""
    norm = [_normalize(ln) for ln in lines]
    if len(norm) < 2:
        raise UnbalancedEntry("Проводка должна содержать минимум две строки")
    codes = set(Account.unscoped.filter(company_id=company_id, code__in={ln.account for ln in norm})
                .values_list("code", flat=True))
    for ln in norm:
        if ln.account not in codes:
            raise UnknownAccount(f"Счёт {ln.account} не найден")
        missing = [f for f in REQUIRED_ANALYTICS.get(ln.account, ()) if not getattr(ln, f)]
        if missing:
            raise MissingAnalytics(f"Счёт {ln.account}: не заданы аналитики {', '.join(missing)}",
                                   details={"account": ln.account, "missing": missing})
    debit = sum((ln.amount_base for ln in norm if ln.side == Side.DEBIT), Decimal("0"))
    credit = sum((ln.amount_base for ln in norm if ln.side == Side.CREDIT), Decimal("0"))
    if debit != credit:
        raise UnbalancedEntry("Дебет не равен кредиту в базовой валюте")
    return norm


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


def close_check(*, company_id, period_type, start_date) -> list[CloseIssue]:
    """Чек-лист перед закрытием месяца/года (docs/WORKFLOWS.md §9.1). Незакрытое не скрывается: неблокирующие
    пункты возвращаются тем же списком с blocking=False."""
    _require_ceo()
    start_date, end_date = period_bounds(period_type, start_date)
    issues = builtin_checks(company_id, period_type, start_date, end_date)
    issues += hooks.run_close_checks(company_id, period_type, start_date, end_date)
    return issues


@transaction.atomic
def close_period(*, company_id, actor_id, period_type, start_date, end_date=None,
                 money_account_id=None) -> FiscalPeriod:
    """Закрывает период. Месяц и год — только CEO и только при отсутствии блокирующих пунктов чек-листа;
    день кассы закрывает сверка (treasury)."""
    carried = []
    if period_type != PeriodType.DAY:
        _require_ceo()
        _lock_period_exclusive(company_id)
        bounds = period_bounds(period_type, start_date)
        if end_date is not None and end_date != bounds[1]:
            raise LedgerError("Границы периода не соответствуют календарным")
        end_date = bounds[1]
        if end_date > business_today():
            raise LedgerError("Нельзя закрыть период, который ещё не завершился")
    elif end_date is None:
        end_date = start_date
    period = _period(company_id, period_type, start_date, end_date, money_account_id)
    if period is not None and period.status == PeriodStatus.CLOSED:
        return period
    if period_type != PeriodType.DAY:
        issues = close_check(company_id=company_id, period_type=period_type, start_date=start_date)
        blocking = [i.as_dict() for i in issues if i.blocking]
        if blocking:
            raise PeriodCloseBlocked("Закрытие периода заблокировано", details={"issues": blocking})
        carried = [i.as_dict() for i in issues]
        hooks.run_close_actions(company_id, actor_id, period_type, start_date, end_date)
        if period_type == PeriodType.YEAR:
            _post_year_close(company_id, actor_id, start_date.year, end_date)
    if period is None:
        period = FiscalPeriod(company_id=company_id, period_type=period_type, start_date=start_date,
                              end_date=end_date, money_account_id=money_account_id)
    period.end_date = end_date
    period.status = PeriodStatus.CLOSED
    period.closed_by_id = actor_id
    period.closed_at = timezone.now()
    period.save()
    audit.record("ledger.period_closed", company_id=company_id, actor_id=actor_id, object_type="fiscal_period",
                 object_id=str(period.pk), data={"type": period_type, "start": str(start_date), "end": str(end_date),
                                                 "carried": carried})
    return period


@transaction.atomic
def reopen_period(*, company_id, actor_id, period_id, reason) -> FiscalPeriod:
    """Повторное открытие — только CEO, с обязательной причиной (канон, ТЗ §27)."""
    _require_ceo()
    if not reason or not reason.strip():
        raise LedgerError("Не указана причина повторного открытия")
    _lock_period_exclusive(company_id)
    period = FiscalPeriod.unscoped.select_for_update().filter(company_id=company_id, pk=period_id).first()
    if period is None:
        raise LedgerError("Период не найден")
    if period.status != PeriodStatus.CLOSED:
        raise LedgerError("Период не закрыт")
    if period.period_type != PeriodType.YEAR and FiscalPeriod.unscoped.filter(
        company_id=company_id, period_type=PeriodType.YEAR, status=PeriodStatus.CLOSED,
        start_date__lte=period.start_date, end_date__gte=period.end_date,
    ).exists():
        raise LedgerError("Период относится к закрытому году: сначала переоткройте год")
    period.status = PeriodStatus.REOPENED
    period.reopened_by_id = actor_id
    period.reopened_at = timezone.now()
    period.reopen_reason = reason
    period.save()
    audit.record("ledger.period_reopened", company_id=company_id, actor_id=actor_id, object_type="fiscal_period",
                 object_id=str(period.pk), data={"reason": reason})
    return period


# ---------------------------------------------------------------- закрытие года (ACCOUNTING_RULES §12)

# Закрывающая проводка года датируется 31 декабря, когда декабрь уже закрыт: это системная операция закрытия.
_year_closing: contextvars.ContextVar[bool] = contextvars.ContextVar("ledger_year_closing", default=False)

RESULT_ACCOUNT = "3020"
OPENING_EQUITY = "3090"


def year_result_lines(company_id, year: int, end_date: dt.date) -> list[Line]:
    """Строки YEAR_CLOSE: сальдо счетов доходов и расходов и сальдо 3090 сворачиваются на 3020.

    Берётся накопленное сальдо на конец года (предыдущие закрытия его уже обнулили), по каждому счёту и набору
    аналитик — чтобы после закрытия счета результата были нулевыми в любом разрезе.
    """
    rows = (EntryLine.unscoped.filter(company_id=company_id, entry_date__lte=end_date)
            .filter(Q(account__type__in=["INCOME", "EXPENSE"]) | Q(account_code=OPENING_EQUITY))
            .values("account_code", *ANALYTIC_FIELDS)
            .annotate(d=Sum("amount_base", filter=Q(side=Side.DEBIT)), c=Sum("amount_base", filter=Q(side=Side.CREDIT)))
            .order_by("account_code", *ANALYTIC_FIELDS))
    zero = Decimal("0.00")
    lines, net = [], zero
    for r in rows:
        balance = (r["d"] or zero) - (r["c"] or zero)  # дебетовое сальдо со знаком
        if not balance:
            continue
        analytics = {f: r[f] for f in ANALYTIC_FIELDS if r[f]}
        side = Side.CREDIT if balance > 0 else Side.DEBIT
        lines.append(Line(r["account_code"], side, abs(balance), **analytics))
        net += balance
    if net:
        lines.append(Line(RESULT_ACCOUNT, Side.DEBIT if net > 0 else Side.CREDIT, abs(net)))
    return lines


def _post_year_close(company_id, actor_id, year: int, end_date: dt.date):
    """Проводка YEAR_CLOSE датой 31 декабря; после переоткрытия года прежняя сторнируется и строится заново."""
    originals = JournalEntry.unscoped.filter(company_id=company_id, operation_type="YEAR_CLOSE", fiscal_year=year,
                                             reversal_of__isnull=True)
    n = originals.count()
    token = _year_closing.set(True)
    try:
        for entry in originals.filter(status=EntryStatus.POSTED):
            reverse_entry(company_id=company_id, actor_id=actor_id, entry_id=entry.pk, adjustment_id=None,
                          idempotency_key=f"year-close:{year}:reverse:{entry.pk}", entry_date=end_date,
                          reason="Повторное закрытие года: закрывающая проводка пересчитана")
        lines = year_result_lines(company_id, year, end_date)
        if len(lines) < 2:
            return None
        return post_entry(
            company_id=company_id, actor_id=actor_id, approved_by_id=actor_id, operation_type="YEAR_CLOSE",
            entry_date=end_date, lines=lines, idempotency_key=f"year-close:{year}:{n + 1}",
            source_type=YEAR_SOURCE_TYPE, description=f"Закрытие {year} года: финансовый результат на 3020",
            is_historical=year == HISTORICAL_YEAR and _historical_mode(company_id))
    finally:
        _year_closing.reset(token)


def year_close_reversal_guard(entry):
    if entry.source_type == YEAR_SOURCE_TYPE:
        return "Закрывающая проводка года пересчитывается переоткрытием и повторным закрытием года"
    return None


def _historical_mode(company_id) -> bool:
    source = OpeningSource.unscoped.filter(company_id=company_id).first()
    return bool(source and source.mode == OpeningMode.HISTORICAL)


# ---------------------------------------------------------------- начальные остатки (канон §9.3)

_switching: contextvars.ContextVar[bool] = contextvars.ContextVar("ledger_opening_switch", default=False)


def _opening_source(company_id, default_mode) -> OpeningSource:
    """Блокирует строку источника остатков; при отсутствии создаёт с режимом default_mode."""
    source = OpeningSource.unscoped.select_for_update().filter(company_id=company_id).first()
    if source is None:
        try:
            with transaction.atomic():
                source = OpeningSource.unscoped.create(company_id=company_id, mode=default_mode)
        except IntegrityError:
            source = OpeningSource.unscoped.select_for_update().get(company_id=company_id)
    return source


_history_channel: contextvars.ContextVar[bool] = contextvars.ContextVar("ledger_history_channel", default=False)


def _ensure_historical_allowed(company_id, sanctioned=False):
    """Историческая проводка допустима только через утверждённые директором каналы.

    До замены — только сама замена (`switch_opening_source`). После замены (в том числе между заменой и закрытием
    2026 года) — только проводка сверки (`approve_history_reconciliation`), закрытие года, сторно и проводка по
    утверждённой корректировке. Прямой вызов `post_entry(is_historical=True)` в обход этих каналов отклоняется:
    иначе в утверждённую историческую цепочку можно было бы дописать операции без решения директора.
    """
    if _switching.get():
        return
    if _opening_source(company_id, OpeningMode.HISTORICAL).mode != OpeningMode.HISTORICAL:
        raise OpeningSourceConflict("Источник остатков — временная проводка: история проводится только заменой")
    if not (sanctioned or _history_channel.get() or _year_closing.get()):
        raise OpeningSourceConflict("История после замены источника проводится только утверждённой сверкой, "
                                    "корректировкой или закрытием года")


def _active_provisional(company_id):
    return JournalEntry.unscoped.filter(company_id=company_id, operation_type="OPENING_PROVISIONAL",
                                        status=EntryStatus.POSTED)


@transaction.atomic
def post_opening_provisional(*, company_id, actor_id, entry_date, lines: Sequence[Line], idempotency_key,
                             scope_id: UUID) -> JournalEntry:
    """Временный начальный остаток пилота по одному объекту учёта (`scope_id`: денежный счёт, контрагент…).

    Единственный источник остатков (канон §9.3): запрещён при историческом источнике; повторный ввод по тому же
    объекту возможен только после сторно действующей проводки.
    """
    _require_ceo()
    found = _existing(company_id, idempotency_key)
    source = _opening_source(company_id, OpeningMode.PROVISIONAL)
    if source.mode != OpeningMode.PROVISIONAL:
        raise OpeningSourceConflict("Начальные остатки уже определены другим источником")
    if found is None and _active_provisional(company_id).filter(source_type=OPENING_SOURCE_TYPE,
                                                                source_id=scope_id).exists():
        raise OpeningSourceConflict("Временный начальный остаток по этому объекту уже введён; замена — через сторно")
    return post_entry(company_id=company_id, actor_id=actor_id, operation_type="OPENING_PROVISIONAL",
                      entry_date=entry_date, lines=lines, idempotency_key=idempotency_key,
                      description="Временный начальный остаток", approved_by_id=actor_id,
                      source_type=OPENING_SOURCE_TYPE, source_id=scope_id)


SNAPSHOT_OBJECTS = ("money_account_id", "employee_id", "counterparty_id", "loan_id")


def balance_sheet_snapshot(company_id, *, by_object: bool = False) -> dict:
    """Остатки активов и обязательств по всему журналу: {(счёт, валюта): (сумма в валюте, сумма в TJS)}.
    Капитал и счета результата не входят: при замене источника меняется их структура, но не остатки статей.
    by_object=True — ключ дополнительно содержит объекты учёта (денежный счёт, сотрудник, контрагент, заём):
    контроль D-21 — перенос между счетами одного вида или между контрагентами не проходит незамеченным."""
    fields = ("account_code", "currency", *(SNAPSHOT_OBJECTS if by_object else ()))
    rows = (EntryLine.unscoped.filter(company_id=company_id, account__type__in=["ASSET", "LIABILITY"])
            .values(*fields)
            .annotate(d=Sum("amount", filter=Q(side=Side.DEBIT)), c=Sum("amount", filter=Q(side=Side.CREDIT)),
                      db=Sum("amount_base", filter=Q(side=Side.DEBIT)),
                      cb=Sum("amount_base", filter=Q(side=Side.CREDIT))))
    zero = Decimal("0.00")
    snap = {}
    for r in rows:
        value = ((r["d"] or zero) - (r["c"] or zero), (r["db"] or zero) - (r["cb"] or zero))
        if value != (zero, zero):
            snap[tuple(r[f] if f in ("account_code", "currency") else (str(r[f]) if r[f] else "")
                       for f in fields)] = value
    return snap


@transaction.atomic
def switch_opening_source(*, company_id, actor_id, historical_entries: Sequence[dict], import_batch_id: UUID,
                          idempotency_key: str, reason: str, backup_reference: str,
                          reconciliation_entries: Sequence[dict] = (),
                          expected_balances: Sequence[dict] | None = None) -> OpeningSource:
    """Атомарная замена временных остатков исторической цепочкой (канон §9.3, решение №4).

    Одна транзакция: исторические проводки 2026 + проводки сверки HISTORY_RECONCILIATION + сторно всех действующих
    OPENING_PROVISIONAL + смена режима. Контроль: остатки каждой статьи активов и обязательств (в валюте и в TJS)
    и каждого объекта учёта (денежный счёт, сотрудник, контрагент, заём; D-21) после замены обязаны совпасть
    с остатками до замены — иначе всё откатывается (`opening_source_conflict`).
    Операции 2027 года не затрагиваются. Каждый элемент historical_entries/reconciliation_entries — аргументы
    post_entry: operation_type, entry_date, lines, key, description, fact_date, doc_confirmation, source_type,
    source_id. Закрытие 2026 года (YEAR_CLOSE) этим каркасом не выполняется.
    """
    _require_ceo()
    if not reason or not reason.strip():
        raise LedgerError("Не указана причина замены источника остатков")
    if not backup_reference or not backup_reference.strip():
        raise BackupNotVerified("Замена источника остатков требует свежей резервной копии")
    if not idempotency_key:
        raise LedgerError("Не задан ключ идемпотентности")
    source = _opening_source(company_id, OpeningMode.PROVISIONAL)
    if source.mode == OpeningMode.HISTORICAL and source.switch_key == idempotency_key:
        return source
    # Копия проверяется по манифесту (существование, база, свежесть, контрольные суммы), а не принимается на слово.
    from .backup_check import verify_backup

    backup = verify_backup(backup_reference.strip())
    if source.mode != OpeningMode.PROVISIONAL:
        raise OpeningSourceConflict("Источник остатков уже заменён или зафиксирован без истории")
    if not historical_entries:
        raise OpeningSourceConflict("Исторический пакет пуст")
    before = balance_sheet_snapshot(company_id)
    before_obj = balance_sheet_snapshot(company_id, by_object=True)
    token = _switching.set(True)
    try:
        for kind, items in (("hist", historical_entries), ("recon", reconciliation_entries)):
            for e in items:
                post_entry(
                    company_id=company_id, actor_id=actor_id, approved_by_id=actor_id, is_historical=True,
                    import_batch_id=import_batch_id,
                    operation_type="HISTORY_RECONCILIATION" if kind == "recon" else e["operation_type"],
                    entry_date=e["entry_date"], lines=e["lines"],
                    idempotency_key=f"{kind}:{import_batch_id}:{e['key']}", description=e.get("description", ""),
                    fact_date=e.get("fact_date"), doc_confirmation=e.get("doc_confirmation", "UNCONFIRMED"),
                    source_type=e.get("source_type", ""), source_id=e.get("source_id"),
                )
        reversed_ids = []
        for entry in _active_provisional(company_id).order_by("entry_date", "number"):
            reverse_entry(company_id=company_id, actor_id=actor_id, entry_id=entry.pk, adjustment_id=None,
                          idempotency_key=f"opening-switch:{entry.pk}", entry_date=entry.entry_date, reason=reason)
            reversed_ids.append(str(entry.pk))
    finally:
        _switching.reset(token)
    after = balance_sheet_snapshot(company_id)
    if after != before:
        diff = [{"account": k[0], "currency": k[1], "before": [str(x) for x in before.get(k, ("0.00", "0.00"))],
                 "after": [str(x) for x in after.get(k, ("0.00", "0.00"))]}
                for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]
        raise OpeningSourceConflict("Остатки после замены не совпадают с остатками до замены",
                                    details={"differences": diff})
    after_obj = balance_sheet_snapshot(company_id, by_object=True)
    if after_obj != before_obj:
        names = ("account", "currency", *SNAPSHOT_OBJECTS)
        diff = [{**dict(zip(names, k, strict=True)),
                 "before": [str(x) for x in before_obj.get(k, ("0.00", "0.00"))],
                 "after": [str(x) for x in after_obj.get(k, ("0.00", "0.00"))]}
                for k in sorted(set(before_obj) | set(after_obj)) if before_obj.get(k) != after_obj.get(k)]
        raise OpeningSourceConflict("Остатки отдельных объектов учёта (денежных счетов, сотрудников, контрагентов, "
                                    "займов) после замены не совпадают с остатками до замены",
                                    details={"differences": diff})
    if expected_balances is not None:
        _check_expected_balances(after, expected_balances)
    source.mode = OpeningMode.HISTORICAL
    source.provisional_entry = None
    source.switch_key = idempotency_key
    source.import_batch_id = import_batch_id
    source.switched_by_id = actor_id
    source.switched_at = timezone.now()
    source.reason = reason
    source.save()
    audit.record("ledger.opening_source_switched", company_id=company_id, actor_id=actor_id,
                 object_type="opening_source", object_id=str(source.pk),
                 data={"mode": source.mode, "reason": reason, "backup": backup,
                       "import_batch_id": str(import_batch_id), "reversed": reversed_ids,
                       "historical": len(historical_entries), "reconciliation": len(reconciliation_entries)})
    return source


def _check_expected_balances(snapshot: dict, expected: Sequence[dict]) -> None:
    """Контроль вызывающего: ожидаемые остатки статей (счёт, валюта, сумма в валюте) после замены."""
    zero = Decimal("0.00")
    diff = []
    for item in expected:
        key = (str(item["account"]), str(item.get("currency") or BASE_CURRENCY).upper())
        actual = snapshot.get(key, (zero, zero))[0]
        if money(item["amount"]) != actual:
            diff.append({"account": key[0], "currency": key[1], "expected": str(money(item["amount"])),
                         "actual": str(actual)})
    if diff:
        raise OpeningSourceConflict("Остатки после замены не совпадают с ожидаемыми", details={"differences": diff})


@transaction.atomic
def approve_history_reconciliation(*, company_id, actor_id, items: Sequence[Line], reason: str,
                                   idempotency_key: str, entry_date: dt.date | None = None) -> list[JournalEntry]:
    """Утверждение сверки на 31.12.2026: по каждой статье — проводка HISTORY_RECONCILIATION с корреспонденцией 3090.

    Доступно только при историческом источнике остатков (до замены расхождения входят в пакет замены).
    items — строки доведения расчётного остатка до фактического (сторона и сумма расхождения).
    """
    _require_ceo()
    if not reason or not reason.strip():
        raise LedgerError("Не указана причина проводки сверки")
    if not items:
        raise LedgerError("Нет расхождений для утверждения")
    entry_date = entry_date or dt.date(HISTORICAL_YEAR, 12, 31)
    source = _opening_source(company_id, OpeningMode.PROVISIONAL)
    if source.mode != OpeningMode.HISTORICAL:
        raise OpeningSourceConflict("Сверка истории утверждается после замены временных остатков исторической "
                                    "цепочкой; до замены расхождения входят в пакет замены")
    entries = []
    token = _history_channel.set(True)
    try:
        for i, line in enumerate(items, start=1):
            norm = _normalize(line)
            if norm.account == OPENING_EQUITY:
                raise InvalidLine("Счёт 3090 — корреспондирующий, в расхождениях не указывается")
            counter = Line(OPENING_EQUITY, Side.CREDIT if norm.side == Side.DEBIT else Side.DEBIT, norm.amount_base)
            entries.append(post_entry(
                company_id=company_id, actor_id=actor_id, approved_by_id=actor_id,
                operation_type="HISTORY_RECONCILIATION", entry_date=entry_date, lines=[line, counter],
                idempotency_key=f"hist-recon:{idempotency_key}:{i}", description=reason, is_historical=True,
                doc_confirmation="UNCONFIRMED", source_type="history_reconciliation"))
    finally:
        _history_channel.reset(token)
    audit.record("ledger.history_reconciliation_approved", company_id=company_id, actor_id=actor_id,
                 object_type="opening_source", object_id=str(source.pk),
                 data={"reason": reason, "entries": [str(e.pk) for e in entries]})
    return entries


@transaction.atomic
def finalize_without_history(*, company_id, actor_id, reason: str) -> OpeningSource:
    """Решение директора: временные остатки становятся окончательными, история 2026 не проводится."""
    _require_ceo()
    if not reason or not reason.strip():
        raise LedgerError("Не указана причина")
    source = _opening_source(company_id, OpeningMode.PROVISIONAL)
    if source.mode == OpeningMode.FINAL_NO_HISTORY:
        return source
    if source.mode != OpeningMode.PROVISIONAL:
        raise OpeningSourceConflict("Источник остатков — историческая цепочка")
    source.mode = OpeningMode.FINAL_NO_HISTORY
    source.switched_by_id = actor_id
    source.switched_at = timezone.now()
    source.reason = reason
    source.save()
    audit.record("ledger.opening_source_finalized", company_id=company_id, actor_id=actor_id,
                 object_type="opening_source", object_id=str(source.pk), data={"reason": reason})
    return source


def opening_source_state(company_id) -> dict:
    """Состояние источника остатков и проверка инварианта «активен ровно один источник»."""
    source = OpeningSource.unscoped.filter(company_id=company_id).first()
    mode = source.mode if source else None
    provisional = _active_provisional(company_id).count()
    historical = JournalEntry.unscoped.filter(company_id=company_id, is_historical=True, status=EntryStatus.POSTED,
                                              reversal_of__isnull=True).count()
    if mode == OpeningMode.HISTORICAL:
        ok = provisional == 0
    elif mode in (OpeningMode.PROVISIONAL, OpeningMode.FINAL_NO_HISTORY):
        ok = historical == 0
    else:
        ok = provisional == 0 and historical == 0
    return {"mode": mode, "provisional_entries": provisional, "historical_entries": historical, "invariant_ok": ok}


# ---------------------------------------------------------------- сверка истории на 31.12.2026 (чтение и ввод факта)

HISTORY_RECON_DATE = dt.date(HISTORICAL_YEAR, 12, 31)
RECON_ANALYTICS = ("money_account_id", "counterparty_id", "employee_id")


def _calculated_balance(company_id, account, currency, as_of, analytics: dict) -> Decimal:
    """Расчётный остаток статьи по книге на дату, в валюте статьи и в естественном знаке счёта."""
    qs = EntryLine.unscoped.filter(company_id=company_id, account_code=account.code, currency=currency,
                                   entry_date__lte=as_of, **analytics)
    sums = qs.aggregate(d=Sum("amount", filter=Q(side=Side.DEBIT)), c=Sum("amount", filter=Q(side=Side.CREDIT)))
    balance = (sums["d"] or Decimal("0.00")) - (sums["c"] or Decimal("0.00"))
    return balance if account.type in ("ASSET", "EXPENSE") else -balance


@transaction.atomic
def set_history_actuals(*, company_id, actor_id, items: Sequence[dict], as_of: dt.date | None = None) -> list:
    """Ввод фактических остатков для сверки истории. Учёт не меняется: это данные для сравнения с расчётом."""
    from .models import HistoryActualBalance

    _require_ceo()
    as_of = as_of or HISTORY_RECON_DATE
    codes = {str(i["account"]) for i in items}
    accounts = {a.code: a for a in Account.unscoped.filter(company_id=company_id, code__in=codes)}
    saved = []
    for item in items:
        account = accounts.get(str(item["account"]))
        if account is None or account.type not in ("ASSET", "LIABILITY"):
            raise InvalidLine("Сверяются только статьи активов и обязательств")
        key = {"as_of": as_of, "account_code": account.code,
               "currency": str(item.get("currency") or BASE_CURRENCY).upper(),
               **{f: item.get(f) or None for f in RECON_ANALYTICS}}
        row = HistoryActualBalance.unscoped.select_for_update().filter(company_id=company_id, **key).first()
        if row is None:
            row = HistoryActualBalance(company_id=company_id, **key)
        row.amount = money(item["amount"])
        row.note = item.get("note") or ""
        row.entered_by_id = actor_id
        row.save()
        saved.append(row)
    audit.record("ledger.history_actuals_entered", company_id=company_id, actor_id=actor_id,
                 object_type="history_reconciliation", object_id=str(as_of), data={"items": len(saved)})
    return saved


def history_reconciliation(company_id, as_of: dt.date | None = None) -> dict:
    """Сверка истории: по каждой введённой статье — расчётный остаток по книге, фактический и расхождение."""
    from .models import HistoryActualBalance

    _require_ceo()
    as_of = as_of or HISTORY_RECON_DATE
    rows = list(HistoryActualBalance.unscoped.filter(company_id=company_id, as_of=as_of)
                .order_by("account_code", "currency", "money_account_id", "counterparty_id", "employee_id"))
    accounts = {a.code: a for a in Account.unscoped.filter(company_id=company_id,
                                                           code__in={r.account_code for r in rows})}
    items = []
    for r in rows:
        analytics = {f: getattr(r, f) for f in RECON_ANALYTICS if getattr(r, f)}
        calculated = _calculated_balance(company_id, accounts[r.account_code], r.currency, as_of, analytics)
        items.append({"id": str(r.pk), "account": r.account_code, "currency": r.currency,
                      **{f: (str(getattr(r, f)) if getattr(r, f) else None) for f in RECON_ANALYTICS},
                      "calculated": calculated, "actual": r.amount, "difference": r.amount - calculated,
                      "note": r.note})
    approved = JournalEntry.unscoped.filter(company_id=company_id, operation_type="HISTORY_RECONCILIATION",
                                            status=EntryStatus.POSTED, reversal_of__isnull=True).count()
    return {"as_of": as_of, "items": items, "open_differences": sum(1 for i in items if i["difference"]),
            "reconciliation_entries": approved, "mode": opening_source_state(company_id)["mode"]}


def history_summary(company_id) -> dict:
    """Сводка исторического учёта 2026: источник остатков, число проводок по признаку документального
    подтверждения, пакеты импорта, закрыт ли год."""
    _require_ceo()
    state = opening_source_state(company_id)
    hist = JournalEntry.unscoped.filter(company_id=company_id, is_historical=True, status=EntryStatus.POSTED,
                                        reversal_of__isnull=True)
    by_doc = {r["doc_confirmation"]: r["n"] for r in hist.values("doc_confirmation").annotate(n=Count("id"))}
    year = FiscalPeriod.unscoped.filter(company_id=company_id, period_type=PeriodType.YEAR,
                                        start_date=dt.date(HISTORICAL_YEAR, 1, 1)).first()
    return {**state, "year": HISTORICAL_YEAR,
            "confirmed_entries": by_doc.get("CONFIRMED", 0), "unconfirmed_entries": by_doc.get("UNCONFIRMED", 0),
            "not_applicable_entries": by_doc.get("NOT_APPLICABLE", 0),
            "import_batches": hist.exclude(import_batch_id__isnull=True).values("import_batch_id").distinct().count(),
            "reconciliation_entries": hist.filter(operation_type="HISTORY_RECONCILIATION").count(),
            "year_closed": bool(year and year.status == PeriodStatus.CLOSED)}


def provisional_balances(company_id) -> list[dict]:
    """Действующие временные начальные остатки (OPENING_PROVISIONAL) по объектам учёта."""
    _require_ceo()
    out = []
    for entry in _active_provisional(company_id).order_by("entry_date", "number"):
        for ln in EntryLine.unscoped.filter(company_id=company_id, entry=entry).exclude(
                account_code=OPENING_EQUITY).order_by("line_no"):
            out.append({"entry_id": str(entry.pk), "number": entry.number, "date": entry.entry_date,
                        "scope_id": entry.source_id and str(entry.source_id), "account": ln.account_code,
                        "side": ln.side, "currency": ln.currency, "amount": ln.amount, "amount_base": ln.amount_base,
                        **{f: (str(getattr(ln, f)) if getattr(ln, f) else None) for f in RECON_ANALYTICS}})
    return out
