"""Чтение главной книги. Конфиденциальные строки не возвращаются ролям, отличным от CEO (приложение + RLS)."""
import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q, Sum

from apps.core.context import current_role

from .models import Account, AccountType, EntryLine, Side
from .services import ANALYTIC_FIELDS, business_today, is_period_closed

ZERO = Decimal("0.00")
DEBIT_NATURE = {AccountType.ASSET, AccountType.EXPENSE}


@dataclass(frozen=True)
class Balance:
    amount_by_currency: dict = field(default_factory=dict)
    amount_base: Decimal = ZERO


def _lines(company_id):
    qs = EntryLine.unscoped.filter(company_id=company_id)
    if current_role() != "CEO":
        qs = qs.filter(is_confidential=False).exclude(account__is_confidential=True)
    return qs


def _account(company_id, code):
    qs = Account.unscoped.filter(company_id=company_id, code=code)
    if current_role() != "CEO":
        qs = qs.filter(is_confidential=False)
    return qs.first()


def _aggregate(qs, debit_nature: bool) -> Balance:
    rows = qs.values("currency").annotate(
        d=Sum("amount", filter=Q(side=Side.DEBIT)), c=Sum("amount", filter=Q(side=Side.CREDIT)),
        db=Sum("amount_base", filter=Q(side=Side.DEBIT)), cb=Sum("amount_base", filter=Q(side=Side.CREDIT)),
    )
    sign = 1 if debit_nature else -1
    by_currency, base = {}, ZERO
    for r in rows:
        by_currency[r["currency"]] = sign * ((r["d"] or ZERO) - (r["c"] or ZERO))
        base += sign * ((r["db"] or ZERO) - (r["cb"] or ZERO))
    return Balance(by_currency, base)


def _check_analytics(analytics):
    unknown = set(analytics) - set(ANALYTIC_FIELDS)
    if unknown:
        raise ValueError(f"Неизвестные аналитики: {unknown}")


def account_balance(company_id, code, *, on_date: dt.date | None = None, **analytics) -> Balance:
    """Сальдо счёта в естественном знаке (актив/расход — дебетовое, остальные — кредитовое)."""
    _check_analytics(analytics)
    account = _account(company_id, code)
    if account is None:
        return Balance()
    qs = _lines(company_id).filter(account_code=code, **analytics)
    if on_date is not None:
        qs = qs.filter(entry_date__lte=on_date)
    return _aggregate(qs, account.type in DEBIT_NATURE)


def turnover(company_id, code, date_from: dt.date, date_to: dt.date, *, exclude_operation_types=(),
             **analytics) -> dict:
    """Обороты за период: {"debit": Balance, "credit": Balance} (суммы положительные).
    `exclude_operation_types` — не учитывать проводки этих типов операций (YEAR_CLOSE для P&L)."""
    _check_analytics(analytics)
    if _account(company_id, code) is None:
        return {"debit": Balance(), "credit": Balance()}
    qs = _lines(company_id).filter(account_code=code, entry_date__gte=date_from, entry_date__lte=date_to, **analytics)
    if exclude_operation_types:
        qs = qs.exclude(entry__operation_type__in=tuple(exclude_operation_types))
    return {
        "debit": _aggregate(qs.filter(side=Side.DEBIT), True),
        "credit": _aggregate(qs.filter(side=Side.CREDIT), False),
    }


def trial_balance(company_id, on_date: dt.date | None = None) -> list[dict]:
    """Оборотно-сальдовая ведомость в базовой валюте: [{code, name, type, debit, credit, balance}]."""
    qs = _lines(company_id)
    if on_date is not None:
        qs = qs.filter(entry_date__lte=on_date)
    sums = {
        r["account_code"]: r
        for r in qs.values("account_code").annotate(
            d=Sum("amount_base", filter=Q(side=Side.DEBIT)), c=Sum("amount_base", filter=Q(side=Side.CREDIT))
        )
    }
    accounts = Account.unscoped.filter(company_id=company_id)
    if current_role() != "CEO":
        accounts = accounts.filter(is_confidential=False)
    result = []
    for acc in accounts.order_by("code"):
        d = (sums.get(acc.code) or {}).get("d") or ZERO
        c = (sums.get(acc.code) or {}).get("c") or ZERO
        balance = d - c if acc.type in DEBIT_NATURE else c - d
        result.append({"code": acc.code, "name": acc.name, "type": acc.type, "debit": d, "credit": c,
                       "balance": balance})
    return result


def posting_date_for(company_id, fact_date: dt.date, today: dt.date | None = None) -> dt.date:
    """Решение №37: дата проводки = фактическая дата операции; если её период закрыт — текущая дата
    (fact_date при этом сохраняется в проводке отдельным полем)."""
    today = today or business_today()
    if fact_date > today or is_period_closed(company_id, fact_date):
        return today
    return fact_date


# ---------------------------------------------------------------------------------------------------------
# Чтение для отчётов (модуль reports) и для экранов «Журнал проводок», «План счетов». Только детерминированный
# расчёт, только Decimal. Конфиденциальные строки отфильтрованы по роли (плюс RLS).
# ---------------------------------------------------------------------------------------------------------

MONEY_FLOW_CODES = ("1005", "1010", "1020", "1030", "1040")


def _period(qs, date_from, date_to):
    if date_from is not None:
        qs = qs.filter(entry_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(entry_date__lte=date_to)
    return qs


def _without(qs, exclude_operation_types):
    """Исключить строки проводок указанных типов операций (например, YEAR_CLOSE для P&L периода)."""
    if exclude_operation_types:
        qs = qs.exclude(entry__operation_type__in=tuple(exclude_operation_types))
    return qs


def chart_with_turnover(company_id, date_from: dt.date, date_to: dt.date, *,
                        exclude_operation_types=()) -> list[dict]:
    """План счетов с оборотами за период в базовой валюте (оборотно-сальдовая ведомость):
    [{code, name, type, is_confidential, opening, debit, credit, closing}] — сальдо в естественном знаке счёта.
    Инвариант: closing = opening ± (debit − credit); сумма debit по всем счетам = сумме credit.
    `exclude_operation_types` убирает проводки этих типов из оборотов периода (не из входящего сальдо):
    так закрытие года (YEAR_CLOSE) не попадает в P&L; closing при этом — «до исключённых проводок»."""
    lines = _lines(company_id)

    def sums(qs):
        return {
            r["account_code"]: ((r["d"] or ZERO), (r["c"] or ZERO))
            for r in qs.values("account_code").annotate(
                d=Sum("amount_base", filter=Q(side=Side.DEBIT)), c=Sum("amount_base", filter=Q(side=Side.CREDIT)))
        }

    before = sums(lines.filter(entry_date__lt=date_from))
    during = sums(_without(lines.filter(entry_date__gte=date_from, entry_date__lte=date_to),
                           exclude_operation_types))
    accounts = Account.unscoped.filter(company_id=company_id)
    if current_role() != "CEO":
        accounts = accounts.filter(is_confidential=False)
    result = []
    for acc in accounts.order_by("code"):
        sign = 1 if acc.type in DEBIT_NATURE else -1
        bd, bc = before.get(acc.code, (ZERO, ZERO))
        d, c = during.get(acc.code, (ZERO, ZERO))
        opening = sign * (bd - bc)
        result.append({"code": acc.code, "name": acc.name, "type": acc.type, "is_confidential": acc.is_confidential,
                       "opening": opening, "debit": d, "credit": c, "closing": opening + sign * (d - c)})
    return result


def turnover_by(company_id, code, date_from: dt.date | None, date_to: dt.date | None, group_by: str,
                *, exclude_operation_types=(), **analytics) -> list[dict]:
    """Обороты счёта за период в разрезе одной аналитики (или "currency"), базовая валюта:
    [{key, debit, credit, net}], net — в естественном знаке счёта. Сумма по строкам = обороту счёта."""
    _check_analytics(analytics)
    if group_by != "currency" and group_by not in ANALYTIC_FIELDS:
        raise ValueError(f"Неизвестная аналитика: {group_by}")
    account = _account(company_id, code)
    if account is None:
        return []
    sign = 1 if account.type in DEBIT_NATURE else -1
    qs = _without(_period(_lines(company_id).filter(account_code=code, **analytics), date_from, date_to),
                  exclude_operation_types)
    rows = qs.values(group_by).annotate(
        d=Sum("amount_base", filter=Q(side=Side.DEBIT)), c=Sum("amount_base", filter=Q(side=Side.CREDIT)),
    ).order_by(group_by)
    return [{"key": r[group_by], "debit": r["d"] or ZERO, "credit": r["c"] or ZERO,
             "net": sign * ((r["d"] or ZERO) - (r["c"] or ZERO))} for r in rows]


def money_flow(company_id, date_from: dt.date, date_to: dt.date, *, include_transit: bool = False) -> list[dict]:
    """Движение денег прямым методом по главной книге: строки денежных счетов 1005–1030 (и 1040 при
    include_transit) с корреспонденцией.

    Возвращает [{account_code, currency, money_account_id, operation_type, corr_account_code, entry_id,
    entry_date, inflow, outflow, inflow_base, outflow_base}] — по одной записи на денежную строку и
    корреспондирующий счёт. Сумма денежной строки распределяется между корреспондирующими счетами
    пропорционально их доле в базовой валюте; остаток округления ложится на последнюю корреспонденцию, поэтому
    сумма (inflow − outflow) по записям строки точно равна сумме самой строки.
    Внутренние перемещения (корреспонденция — тоже денежный счёт) возвращаются с corr_account_code денежного
    счёта: отчёт сам решает, показывать ли их.
    """
    codes = MONEY_FLOW_CODES if include_transit else MONEY_FLOW_CODES[:-1]
    money_lines = list(
        _lines(company_id).filter(account_code__in=codes, entry_date__gte=date_from, entry_date__lte=date_to)
        .select_related("entry").order_by("entry_date", "entry__number", "line_no"))
    if not money_lines:
        return []
    entry_ids = {ln.entry_id for ln in money_lines}
    by_entry: dict = {}
    for ln in _lines(company_id).filter(entry_id__in=entry_ids).order_by("entry_id", "line_no"):
        by_entry.setdefault(ln.entry_id, []).append(ln)
    out = []
    for ln in money_lines:
        opposite = [o for o in by_entry[ln.entry_id] if o.side != ln.side and o.pk != ln.pk]
        total_base = sum((o.amount_base for o in opposite), ZERO)
        shares = _split(ln.amount, ln.amount_base, opposite, total_base)
        for corr_code, amount, amount_base in shares:
            is_in = ln.side == Side.DEBIT
            out.append({
                "account_code": ln.account_code, "currency": ln.currency, "money_account_id": ln.money_account_id,
                "operation_type": ln.entry.operation_type, "corr_account_code": corr_code,
                "entry_id": ln.entry_id, "entry_date": ln.entry_date,
                "inflow": amount if is_in else ZERO, "outflow": ZERO if is_in else amount,
                "inflow_base": amount_base if is_in else ZERO, "outflow_base": ZERO if is_in else amount_base,
            })
    return out


def _split(amount: Decimal, amount_base: Decimal, opposite, total_base: Decimal):
    """Распределение суммы денежной строки по корреспондирующим счетам; сумма долей = исходной сумме."""
    if not opposite or total_base == ZERO:
        return [("", amount, amount_base)]
    grouped: dict = {}
    for o in opposite:
        grouped[o.account_code] = grouped.get(o.account_code, ZERO) + o.amount_base
    codes = sorted(grouped)
    cent = Decimal("0.01")
    result, left, left_base = [], amount, amount_base
    for i, code in enumerate(codes):
        if i == len(codes) - 1:
            part, part_base = left, left_base
        else:
            part = (amount * grouped[code] / total_base).quantize(cent)
            part_base = (amount_base * grouped[code] / total_base).quantize(cent)
            left -= part
            left_base -= part_base
        result.append((code, part, part_base))
    return result


def journal(company_id, *, date_from=None, date_to=None, account_code=None, operation_type=None, project_id=None,
            payment_request_id=None, status=None):
    """Журнал проводок (QuerySet JournalEntry, новые сверху). Фильтры по строкам — «есть хотя бы одна строка»."""
    from .models import JournalEntry

    qs = JournalEntry.unscoped.filter(company_id=company_id)
    if current_role() != "CEO":
        qs = qs.filter(is_confidential=False)
    qs = _period(qs, date_from, date_to)
    if operation_type:
        qs = qs.filter(operation_type=operation_type)
    if status:
        qs = qs.filter(status=status)
    line_filter = {}
    if account_code:
        line_filter["account_code"] = account_code
    if project_id:
        line_filter["project_id"] = project_id
    if payment_request_id:
        line_filter["payment_request_id"] = payment_request_id
    if line_filter:
        ids = _lines(company_id).filter(**line_filter).values("entry_id")
        qs = qs.filter(pk__in=ids)
    return qs.order_by("-entry_date", "-fiscal_year", "-number")


def entry_with_lines(company_id, entry_id):
    """Проводка и её строки; None, если не существует или закрыта для роли."""
    from .models import JournalEntry

    qs = JournalEntry.unscoped.filter(company_id=company_id, pk=entry_id)
    if current_role() != "CEO":
        qs = qs.filter(is_confidential=False)
    entry = qs.first()
    if entry is None:
        return None
    return entry, list(_lines(company_id).filter(entry_id=entry.pk).order_by("line_no"))


def account_lines(company_id, code, date_from: dt.date | None, date_to: dt.date | None, *,
                  exclude_operation_types=(), limit: int | None = None, offset: int = 0, **analytics) -> dict:
    """Строки проводок по счёту за период с аналитиками — раскрытие строки отчёта (P&L, баланс) до операций.

    Возвращает {"total": n, "debit": D, "credit": C, "net": N, "rows": [...]}: суммы в базовой валюте считаются
    по ВСЕМ строкам отбора (не только по странице), net — в естественном знаке счёта; сумма rows без limit
    равна обороту `turnover_by`/`chart_with_turnover` с теми же параметрами. Для роли не-CEO конфиденциальные
    строки, проводки и счета исключены (как во всех селекторах книги); закрытый счёт — пустой результат.
    """
    _check_analytics(analytics)
    empty = {"total": 0, "debit": ZERO, "credit": ZERO, "net": ZERO, "rows": []}
    account = _account(company_id, code)
    if account is None:
        return empty
    sign = 1 if account.type in DEBIT_NATURE else -1
    qs = _without(_period(_lines(company_id).filter(account_code=code, **analytics), date_from, date_to),
                  exclude_operation_types)
    if current_role() != "CEO":
        qs = qs.filter(entry__is_confidential=False)
    agg = qs.aggregate(d=Sum("amount_base", filter=Q(side=Side.DEBIT)),
                       c=Sum("amount_base", filter=Q(side=Side.CREDIT)))
    debit, credit = agg["d"] or ZERO, agg["c"] or ZERO
    total = qs.count()
    page = qs.select_related("entry").order_by("entry_date", "entry__number", "line_no")
    if limit is not None:
        page = page[offset:offset + limit]
    elif offset:
        page = page[offset:]
    rows = [{
        "entry_id": ln.entry_id, "entry_number": ln.entry.number, "entry_date": ln.entry_date,
        "fact_date": ln.entry.fact_date, "operation_type": ln.entry.operation_type,
        "description": ln.entry.description, "status": ln.entry.status,
        "source_type": ln.entry.source_type, "source_id": ln.entry.source_id,
        "line_no": ln.line_no, "side": ln.side, "currency": ln.currency, "amount": ln.amount,
        "amount_base": ln.amount_base, "fx_rate": ln.fx_rate,
        "signed_base": sign * (ln.amount_base if ln.side == Side.DEBIT else -ln.amount_base),
        **{f: getattr(ln, f) for f in ANALYTIC_FIELDS},
    } for ln in page]
    return {"total": total, "debit": debit, "credit": credit, "net": sign * (debit - credit), "rows": rows}


def entry_by_idempotency_key(company_id, idempotency_key):
    """Проведённая проводка с этим ключом идемпотентности или None (только чтение; для повторов команд)."""
    from .models import JournalEntry

    return JournalEntry.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key).first()
