"""Курсы валют и переоценка валютных статей (docs/FINANCIAL_MODEL.md п. 3.5, ACCOUNTING_RULES §10).

Переоценка доводит балансовую стоимость каждой монетарной валютной статьи до «остаток в валюте × курс на дату»
строкой с amount = 0, amount_base = Δ. Она НЕ сторнируется в следующем периоде: меняется балансовая стоимость,
и последующий реализованный результат считается уже от неё. Авансы 1210 и 2020 не переоцениваются.
"""
import datetime as dt
import hashlib
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Q, Sum

from apps.audit import services as audit
from apps.core.context import current_role
from apps.core.models import CompanySettings, Currency, FxRate
from apps.ledger import services as ledger
from apps.ledger.exceptions import InvalidLine
from apps.ledger.models import EntryLine, PeriodType
from apps.ledger.services import Line, business_today

from .balances import lock_accounts
from .exceptions import (
    Forbidden,
    FxLimitExceeded,
    FxRateRequired,
    FxRevaluationBackdated,
    NbtNotConfigured,
    TreasuryError,
)
from .models import FxRevaluation, MoneyAccount, RevaluationTrigger

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
RATE_Q = Decimal("0.00000001")
BASE = "TJS"
# Монетарные статьи, подлежащие переоценке (FINANCIAL_MODEL п. 3.5)
REVAL_CODES = ("1005", "1010", "1020", "1030", "1040", "1100", "1200", "2010", "2040", "2041", "2050")
GROUP_FIELDS = ("account_code", "money_account_id", "employee_id", "counterparty_id", "project_id",
                "payment_request_id", "loan_id")
SOURCE_TYPE = "fx_revaluation"


def _require_ceo():
    if current_role() != "CEO":
        raise Forbidden("Действие доступно только генеральному директору")


# ---------------------------------------------------------------- курсы

def rate_row(company_id, currency: str, on_date: dt.date):
    """Последний известный курс на дату: самая поздняя дата курса, внутри даты — самая поздняя запись."""
    return (FxRate.unscoped.filter(company_id=company_id, currency_id=currency, rate_date__lte=on_date)
            .order_by("-rate_date", "-created_at").first())


def list_rates(company_id, currency=None, on_date=None):
    qs = FxRate.unscoped.filter(company_id=company_id)
    if currency:
        qs = qs.filter(currency_id=currency.upper())
    if on_date:
        qs = qs.filter(rate_date__lte=on_date)
    return qs.order_by("-rate_date", "-created_at")


@transaction.atomic
def record_rate(*, company_id, actor_id, currency, rate, rate_date, source="MANUAL") -> FxRate:
    """Ввод курса на дату. Существующие записи не изменяются: исправление — новая запись на ту же дату."""
    _require_ceo()
    return _insert_rate(company_id=company_id, actor_id=actor_id, currency=currency, rate=rate, rate_date=rate_date,
                        source=source)


def _insert_rate(*, company_id, actor_id, currency, rate, rate_date, source) -> FxRate:
    currency = (currency or "").upper()
    if currency == BASE or not Currency.objects.filter(code=currency, is_active=True).exists():
        raise TreasuryError("Валюта не найдена или не активна")
    if isinstance(rate, float):
        raise InvalidLine("float запрещён для курса")
    rate = Decimal(str(rate))
    if not rate.is_finite() or rate <= 0 or rate != rate.quantize(RATE_Q):
        raise InvalidLine("Курс должен быть положительным, не более 8 знаков после запятой")
    if rate_date > business_today():
        raise TreasuryError("Курс на будущую дату не вводится")
    if source not in ("MANUAL", "NBT"):
        raise TreasuryError("Недопустимый источник курса")
    row = FxRate.unscoped.create(company_id=company_id, currency_id=currency, rate=rate, rate_date=rate_date,
                                 source=source, created_by_id=actor_id)
    audit.record("treasury.fx_rate_recorded", company_id=company_id, actor_id=actor_id, object_type="fx_rate",
                 object_id=str(row.pk), data={"currency": currency, "rate": str(rate), "date": str(rate_date),
                                              "source": source})
    return row


class NbtRateLoader:
    """Каркас загрузчика официального курса НБТ. Сетевого вызова нет: адрес источника и разрешение на внешние
    запросы задаются при развёртывании (сайт НБТ из среды разработки недоступен). Подкласс реализует fetch()."""

    def fetch(self, currency: str, on_date: dt.date) -> Decimal:
        raise NbtNotConfigured("Загрузка курсов НБТ не настроена: введите курс вручную")


_nbt_loader = NbtRateLoader()


def set_nbt_loader(loader) -> None:
    global _nbt_loader
    _nbt_loader = loader


@transaction.atomic
def sync_nbt_rates(*, company_id, actor_id, on_date: dt.date, currencies=None) -> list[FxRate]:
    """Загружает курсы НБТ на дату через настроенный загрузчик. Повтор на ту же дату с тем же курсом — без записи."""
    _require_ceo()
    codes = currencies or list(
        Currency.objects.filter(is_active=True).exclude(code=BASE).values_list("code", flat=True))
    rows = []
    for code in codes:
        rate = _nbt_loader.fetch(code, on_date)
        same = FxRate.unscoped.filter(company_id=company_id, currency_id=code, rate_date=on_date, source="NBT",
                                      rate=rate).first()
        rows.append(same or record_rate(company_id=company_id, actor_id=actor_id, currency=code, rate=rate,
                                        rate_date=on_date, source="NBT"))
    return rows


def load_nbt_rates_system(*, company_id, on_date: dt.date, currencies=None) -> dict:
    """Фоновая загрузка курсов НБТ от имени системы (контекст роли SYSTEM, без пользователя).

    Идемпотентно по (валюта, дата, источник NBT): если курс НБТ на дату уже есть — новая запись не создаётся,
    даже при другом значении (расхождение возвращается в `mismatch` для ручного разбора директором).
    Не настроенный источник — не ошибка задачи: `{"status": "not_configured"}`, курс вводится вручную.
    """
    import uuid

    from apps.core.rls import SYSTEM_ROLE, rls_context

    company_id = company_id if isinstance(company_id, uuid.UUID) else uuid.UUID(str(company_id))
    with rls_context(company_id, None, SYSTEM_ROLE):
        codes = currencies or list(
            Currency.objects.filter(is_active=True).exclude(code=BASE).values_list("code", flat=True))
        out = {"status": "ok", "created": [], "existing": [], "mismatch": []}
        for code in codes:
            try:
                rate = Decimal(str(_nbt_loader.fetch(code, on_date)))
            except NbtNotConfigured:
                return {"status": "not_configured", "created": [], "existing": [], "mismatch": []}
            same = FxRate.unscoped.filter(company_id=company_id, currency_id=code, rate_date=on_date,
                                          source="NBT").order_by("created_at").first()
            if same is not None:
                out["existing" if same.rate == rate else "mismatch"].append(code)
                continue
            _insert_rate(company_id=company_id, actor_id=None, currency=code, rate=rate, rate_date=on_date,
                         source="NBT")
            out["created"].append(code)
        return out


# ---------------------------------------------------------------- лимиты обмена

def exchange_limits(company_id) -> tuple[Decimal | None, Decimal | None]:
    """(лимит одной операции, лимит за день) в TJS-эквиваленте из настроек компании; None — не задано."""
    row = CompanySettings.unscoped.filter(company_id=company_id).first()
    if row is None:
        return None, None
    return row.fx_exchange_limit_per_operation, row.fx_exchange_limit_per_day


def check_exchange_limit(company_id, actor_id, amount_base: Decimal, day: dt.date) -> None:
    """Лимиты обмена для ролей, отличных от CEO. Строгий вариант до решения директора: пока хотя бы один
    лимит не задан, обмен выполняет только директор."""
    if current_role() == "CEO":
        return
    per_operation, per_day = exchange_limits(company_id)
    if per_operation is None or per_day is None:
        raise FxLimitExceeded("Лимиты обмена валют не заданы: обмен выполняет генеральный директор")
    if amount_base > per_operation:
        raise FxLimitExceeded("Сумма обмена превышает лимит одной операции: требуется решение директора")
    from .models import FxExchange

    done = ZERO
    for x in FxExchange.unscoped.filter(company_id=company_id, responsible_id=actor_id, exchanged_at=day) \
            .select_related("from_account"):
        done += x.amount_from if x.from_account.currency == BASE else x.amount_to
    if done + amount_base > per_day:
        raise FxLimitExceeded("Сумма обменов за день превышает дневной лимит: требуется решение директора")


# ---------------------------------------------------------------- переоценка

def _positions(company_id, as_of: dt.date, currencies=None):
    qs = EntryLine.unscoped.filter(company_id=company_id, account_code__in=REVAL_CODES, entry_date__lte=as_of)
    qs = qs.exclude(currency=BASE)
    if currencies:
        qs = qs.filter(currency__in=currencies)
    rows = qs.values("currency", *GROUP_FIELDS).annotate(
        d=Sum("amount", filter=Q(side="DEBIT")), c=Sum("amount", filter=Q(side="CREDIT")),
        db=Sum("amount_base", filter=Q(side="DEBIT")), cb=Sum("amount_base", filter=Q(side="CREDIT")))
    out = []
    for r in rows:
        amount = (r["d"] or ZERO) - (r["c"] or ZERO)
        base = (r["db"] or ZERO) - (r["cb"] or ZERO)
        if amount or base:
            out.append({"currency": r["currency"], **{f: r[f] for f in GROUP_FIELDS}, "amount": amount, "base": base})
    return sorted(out, key=lambda p: (p["currency"], p["account_code"], *(str(p[f] or "") for f in GROUP_FIELDS[1:])))


def revaluation_preview(*, company_id, as_of: dt.date, currencies=None) -> list[dict]:
    """Расчёт без проведения: по каждой статье — остаток в валюте, стоимость до и после, разница."""
    _require_ceo()
    result = []
    for p in _positions(company_id, as_of, currencies):
        row = rate_row(company_id, p["currency"], as_of)
        if row is None:
            raise FxRateRequired(f"Не задан курс {p['currency']} на {as_of}")
        target = (p["amount"] * row.rate).quantize(CENT, rounding=ROUND_HALF_UP)
        result.append({**p, "rate": row.rate, "rate_date": row.rate_date, "rate_source": row.source,
                       "base_after": target, "delta": target - p["base"]})
    return result


def _item_key(p) -> str:
    raw = "|".join(str(p[f] or "") for f in GROUP_FIELDS)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


@transaction.atomic
def revalue(*, company_id, actor_id, as_of: dt.date, idempotency_key: str, currencies=None,
            trigger: str = RevaluationTrigger.MANUAL) -> list[FxRevaluation]:
    """Проводит переоценку на дату: по одной проводке FX_REVAL_GAIN / FX_REVAL_LOSS на статью.

    Положительная разница (рост актива / снижение обязательства): Дт статья / Кт 4031; отрицательная:
    Дт 6051 / Кт статья. Статьи со скрытыми счетами дают конфиденциальные проводки (правило главной книги).
    Повтор с тем же ключом возвращает прежний результат.
    """
    _require_ceo()
    if not idempotency_key:
        raise TreasuryError("Не задан ключ идемпотентности")
    if as_of > business_today():
        raise TreasuryError("Переоценка на будущую дату не выполняется")
    existing = list(FxRevaluation.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key)
                    .order_by("currency"))
    if existing:
        if any(r.as_of != as_of for r in existing):
            raise ledger.IdempotencyConflict("Ключ идемпотентности уже использован с другим содержимым")
        return existing
    if trigger == RevaluationTrigger.MANUAL:
        # Строгий вариант: ручная переоценка задним числом не выполняется, если после её даты валюта уже
        # двигалась — более поздние списания посчитаны от прежней балансовой стоимости, и поправка легла бы на
        # остаток, которого на счёте может уже не быть. Переоценка при закрытии месяца допускается: остаток
        # стоимости без валюты снимает следующая переоценка (итог 4030 + 4031 − 6050 − 6051 остаётся верным).
        later = EntryLine.unscoped.filter(company_id=company_id, entry_date__gt=as_of).exclude(currency=BASE).exclude(
            amount=0)
        if currencies:
            later = later.filter(currency__in=currencies)
        if later.exists():
            raise FxRevaluationBackdated("После даты переоценки уже есть движения валюты: переоценка задним числом "
                                         "выполняется только закрытием месяца")
    money_ids = list(MoneyAccount.unscoped.filter(company_id=company_id).exclude(currency=BASE)
                     .values_list("pk", flat=True))
    lock_accounts(company_id, money_ids)  # остатки не меняются между расчётом и проведением
    by_currency: dict = {}
    for p in revaluation_preview(company_id=company_id, as_of=as_of, currencies=currencies):
        by_currency.setdefault(p["currency"], []).append(p)
    result = []
    for currency, positions in by_currency.items():
        gain = loss = ZERO
        items = []
        for p in positions:
            delta = p["delta"]
            analytics = {f: p[f] for f in GROUP_FIELDS[1:] if p[f]}
            item = {"account": p["account_code"], **{k: str(v) for k, v in analytics.items()},
                    "amount": str(p["amount"]), "base_before": str(p["base"]), "base_after": str(p["base_after"]),
                    "delta": str(delta), "entry_id": None}
            if delta:
                fx = {"fx_rate": p["rate"], "fx_rate_source": p["rate_source"], "fx_rate_date": p["rate_date"]}
                if delta > 0:
                    op, gain = "FX_REVAL_GAIN", gain + delta
                    lines = [Line(p["account_code"], "DEBIT", ZERO, currency, amount_base=delta, **fx, **analytics),
                             Line("4031", "CREDIT", delta)]
                else:
                    op, loss = "FX_REVAL_LOSS", loss - delta
                    lines = [Line("6051", "DEBIT", -delta),
                             Line(p["account_code"], "CREDIT", ZERO, currency, amount_base=-delta, **fx, **analytics)]
                entry = ledger.post_entry(
                    company_id=company_id, actor_id=actor_id, operation_type=op, entry_date=as_of,
                    idempotency_key=f"reval:{idempotency_key}:{currency}:{_item_key(p)}",
                    source_type=SOURCE_TYPE, approved_by_id=actor_id,
                    description=f"Переоценка {currency} на {as_of} по курсу {p['rate']}", lines=lines)
                item["entry_id"] = str(entry.pk)
            items.append(item)
        head = positions[0]
        rev = FxRevaluation.unscoped.create(
            company_id=company_id, as_of=as_of, currency=currency, rate=head["rate"],
            rate_source=head["rate_source"], rate_date=head["rate_date"], trigger=trigger, gain_total=gain,
            loss_total=loss, items=items, created_by_id=actor_id, idempotency_key=idempotency_key)
        audit.record("treasury.fx_revaluation", company_id=company_id, actor_id=actor_id,
                     object_type="fx_revaluation", object_id=str(rev.pk),
                     data={"as_of": str(as_of), "currency": currency, "gain": str(gain), "loss": str(loss),
                           "trigger": trigger})
        result.append(rev)
    return result


def list_revaluations(company_id):
    _require_ceo()
    return FxRevaluation.unscoped.filter(company_id=company_id).order_by("-as_of", "-created_at")


# ---------------------------------------------------------------- связь с закрытием периода

def fx_close_checks(company_id, period_type, start_date, end_date) -> list:
    """Закрытие месяца выполняет переоценку — для каждой валюты с остатком нужен курс на дату закрытия."""
    from apps.ledger.periods import CloseIssue

    if period_type != PeriodType.MONTH:
        return []
    issues, missing, stale = [], [], []
    for currency in sorted({p["currency"] for p in _positions(company_id, end_date)}):
        row = rate_row(company_id, currency, end_date)
        if row is None:
            missing.append(currency)
        elif row.rate_date != end_date:
            stale.append(f"{currency}: курс от {row.rate_date}")
    if missing:
        issues.append(CloseIssue("fx_rate_missing", "Нет курса для переоценки валютных остатков", len(missing), True,
                                 tuple(missing)))
    if stale:
        issues.append(CloseIssue("fx_rate_stale", "Курс на дату закрытия не введён: будет использован последний "
                                 "известный", len(stale), False, tuple(stale)))
    return issues


def revalue_on_close(company_id, actor_id, period_type, start_date, end_date) -> None:
    """Действие закрытия месяца: переоценка на последний день. Ключ уникален для каждого закрытия,
    поэтому после переоткрытия и исправлений повторное закрытие доводит стоимость заново."""
    if period_type != PeriodType.MONTH:
        return
    n = FxRevaluation.unscoped.filter(company_id=company_id, as_of=end_date,
                                      trigger=RevaluationTrigger.PERIOD_CLOSE).values("idempotency_key").distinct().count()
    revalue(company_id=company_id, actor_id=actor_id, as_of=end_date, idempotency_key=f"close:{start_date}:{n + 1}",
            trigger=RevaluationTrigger.PERIOD_CLOSE)
