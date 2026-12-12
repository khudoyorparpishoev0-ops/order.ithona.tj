"""Команды займов. Только CEO. Получение займа — не доход, погашение основного долга — не расход;
проценты начисляются расходом 6030 независимо от уплаты. Проводки — только по матрице ACCOUNTING_RULES."""
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.numbering import next_number
from apps.core.timeutils import business_today
from apps.ledger import selectors as ledger_selectors
from apps.ledger import services as ledger
from apps.ledger.services import Line
from apps.treasury import selectors as treasury_selectors
from apps.treasury import services as treasury

from . import selectors
from .models import InterestMethod, LenderKind, Loan, LoanOperation, LoanScheduleLine

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
BASE = "TJS"
SOURCE = selectors.SOURCE


def err(code, message, status=422):
    return DomainError(code, message, status=status)


def not_found():
    return DomainError("not_found", "Не найдено", status=404)


def _require_ceo():
    if current_role() != "CEO":
        raise not_found()  # для остальных ролей модуля не существует


def _amount(value, *, allow_zero=False) -> Decimal:
    if isinstance(value, float):
        raise err("invalid_amount", "float запрещён для денежных сумм")
    value = Decimal(str(value))
    if not value.is_finite() or value != value.quantize(CENT) or value < 0 or (value == 0 and not allow_zero):
        raise err("invalid_amount", "Сумма должна быть положительной, не более двух знаков")
    return value


def _date(value, name="date"):
    value = value or business_today()
    if value > business_today():
        raise err("invalid_date", f"Дата не может быть в будущем: {name}")
    return value


def _rate(currency, on_date, fx_rate=None) -> Decimal:
    if currency == BASE:
        return Decimal("1")
    rate = Decimal(str(fx_rate)) if fx_rate else treasury.get_rate(current_company_id(), currency, on_date)
    if rate is None or rate <= 0:
        raise err("fx_rate_required", "Не задан курс валюты на дату операции")
    return rate


def _to_base(amount, rate) -> Decimal:
    return (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)


def _share(base_total, part, whole) -> Decimal:
    if whole <= 0 or part >= whole:
        return base_total
    return (base_total * part / whole).quantize(CENT, rounding=ROUND_HALF_UP)


def _locked(loan_id) -> Loan:
    """Блокировка строки займа; в денежных командах ей предшествует блокировка счёта."""
    loan = Loan.objects.select_for_update().filter(pk=loan_id).first()
    if loan is None:
        raise not_found()
    return loan


def _locked_with_account(loan_id, account_id):
    """Канон §1.5: денежный счёт блокируется раньше строки займа («прочие»)."""
    loan = Loan.objects.filter(pk=loan_id).first()
    if loan is None:
        raise not_found()
    account = _account(loan, account_id)
    treasury.lock_accounts(loan.company_id, [account.pk])
    return _locked(loan_id), account


def _account(loan, account_id):
    try:
        account = treasury_selectors.get_account(loan.company_id, current_user_id(), account_id)
    except DomainError as exc:
        raise err("unknown_account", "Счёт не найден") from exc
    if account.currency != loan.currency:
        raise err("currency_mismatch", "Валюта счёта не совпадает с валютой займа")
    return account


def _op(loan, kind, amount, base, op_date, entry, key, account=None, comment="", period_from=None):
    return LoanOperation.objects.create(
        company_id=loan.company_id, loan=loan, kind=kind, amount=amount, amount_base=base, op_date=op_date,
        period_from=period_from, money_account_id=account.pk if account else None, entry=entry,
        comment=comment or "", created_by_id=current_user_id(), batch_key=key)


def _audit(action, loan, **data):
    audit.record(action, object_type="loan", object_id=loan.pk,
                 data={"number": loan.number, **{k: str(v) for k, v in data.items()}})


@transaction.atomic
def create_loan(data: dict, idempotency_key: str):
    """Договор займа. Проводок не создаёт: обязательство возникает при получении денег."""
    _require_ceo()
    found = Loan.objects.filter(idempotency_key=idempotency_key).first()
    if found:
        return found, False
    method = data.get("interest_method") or InterestMethod.NONE
    rate = Decimal(str(data.get("interest_rate") or "0"))
    fixed = _amount(data.get("fixed_interest") or "0", allow_zero=True)
    if data["lender_kind"] not in LenderKind.values or method not in InterestMethod.values:
        raise err("invalid_value", "Недопустимый вид кредитора или способ расчёта процентов")
    if method == InterestMethod.SIMPLE and not Decimal("0") < rate <= Decimal("1000"):
        raise err("invalid_rate", "Укажите годовую ставку в процентах")
    if method == InterestMethod.FIXED and fixed <= 0:
        raise err("invalid_fixed_interest", "Укажите фиксированную сумму процентов за период")
    if data["due_date"] < data["issued_at"]:
        raise err("invalid_period", "Срок возврата раньше даты договора")
    loan = Loan.objects.create(
        company_id=current_company_id(), number=next_number("loan"), lender=data["lender"].strip(),
        lender_kind=data["lender_kind"], contract_number=data.get("contract_number", ""),
        principal=_amount(data["principal"]), currency=(data.get("currency") or BASE).upper(),
        interest_method=method, interest_rate=rate if method == InterestMethod.SIMPLE else Decimal("0"),
        fixed_interest=fixed if method == InterestMethod.FIXED else ZERO, issued_at=data["issued_at"],
        due_date=data["due_date"], comment=data.get("comment", ""), created_by_id=current_user_id(),
        idempotency_key=idempotency_key)
    _audit("loans.loan_created", loan, principal=loan.principal, currency=loan.currency)
    return loan, True


@transaction.atomic
def set_schedule(loan_id, lines: list[dict]):
    """График погашения по договору (заменяется целиком). Проводок не создаёт."""
    _require_ceo()
    loan = _locked(loan_id)
    total = ZERO
    rows = []
    for ln in lines:
        principal = _amount(ln.get("principal") or "0", allow_zero=True)
        interest = _amount(ln.get("interest") or "0", allow_zero=True)
        if principal == 0 and interest == 0:
            raise err("invalid_schedule", "В строке графика нет суммы")
        if ln["due_date"] < loan.issued_at:
            raise err("invalid_schedule", "Срок платежа раньше даты договора")
        total += principal
        rows.append(LoanScheduleLine(company_id=loan.company_id, loan=loan, due_date=ln["due_date"],
                                     principal=principal, interest=interest))
    if total > loan.principal:
        raise err("invalid_schedule", "Основной долг по графику больше суммы займа")
    LoanScheduleLine.objects.filter(loan=loan).delete()
    LoanScheduleLine.objects.bulk_create(rows)
    _audit("loans.schedule_set", loan, lines=len(rows), principal=total)
    return loan


@transaction.atomic
def draw_down(loan_id, data: dict, idempotency_key: str):
    """Получение займа: Дт деньги / Кт 2040 (LOAN_RECEIVE). Не доход."""
    _require_ceo()
    loan, account = _locked_with_account(loan_id, data["money_account_id"])
    found = LoanOperation.objects.filter(batch_key=idempotency_key, kind="DRAWDOWN").first()
    if found:
        return loan, found, False
    amount = _amount(data["amount"])
    if loan.drawn_total + amount > loan.principal:
        raise err("exceeds_principal", "Получено больше суммы займа по договору")
    received_on = _date(data.get("received_on"), "received_on")
    if received_on < loan.issued_at:
        raise err("invalid_date", "Дата получения раньше даты договора")
    rate = _rate(loan.currency, received_on, data.get("fx_rate"))
    base = _to_base(amount, rate)
    foreign = loan.currency != BASE
    entry = treasury.receive_to_account(
        company_id=loan.company_id, actor_id=current_user_id(), money_account_id=account.pk, amount=amount,
        operation_type="LOAN_RECEIVE", entry_date=received_on, idempotency_key=f"loan:{idempotency_key}:draw",
        description=f"Получен заём №{loan.number}: {loan.lender}", source_type=SOURCE, source_id=loan.pk,
        credit_line=Line("2040", "CREDIT", amount, loan.currency, amount_base=base, loan_id=loan.pk,
                         fx_rate=rate if foreign else None, fx_rate_source="MANUAL" if foreign else None))
    loan.drawn_total += amount
    loan.principal_base += base
    loan.save(update_fields=["drawn_total", "principal_base"])
    op = _op(loan, "DRAWDOWN", amount, base, received_on, entry, idempotency_key, account, data.get("comment", ""))
    _audit("loans.drawdown", loan, amount=amount)
    return loan, op, True


@transaction.atomic
def accrue_interest(loan_id, data: dict, idempotency_key: str):
    """Начисление процентов: Дт 6030 / Кт 2041 (LOAN_INTEREST_ACCRUE) — независимо от уплаты.
    Сумму считает детерминированный расчёт по условиям займа; иную сумму (по выписке кредитора) задаёт CEO."""
    _require_ceo()
    loan = _locked(loan_id)
    found = LoanOperation.objects.filter(batch_key=idempotency_key, kind="INTEREST_ACCRUAL").first()
    if found:
        return loan, found, False
    if loan.interest_method == InterestMethod.NONE:
        raise err("interest_free", "Заём беспроцентный")
    accrue_to = _date(data.get("accrue_to"), "accrue_to")
    suggested, start = selectors.suggested_interest(loan, accrue_to)
    if start is None:
        raise err("not_drawn", "Заём ещё не получен")
    if accrue_to <= start:
        raise err("already_accrued", "Проценты по эту дату уже начислены", 409)
    amount = _amount(data["amount"]) if data.get("amount") is not None else suggested
    if amount <= 0:
        raise err("nothing_to_accrue", "За период нет процентов к начислению")
    base = _to_base(amount, _rate(loan.currency, accrue_to, data.get("fx_rate")))
    uid = current_user_id()
    entry = ledger.post_entry(
        company_id=loan.company_id, actor_id=uid, operation_type="LOAN_INTEREST_ACCRUE",
        entry_date=ledger_selectors.posting_date_for(loan.company_id, accrue_to), fact_date=accrue_to,
        idempotency_key=f"loan:{idempotency_key}:accrue", approved_by_id=uid, source_type=SOURCE, source_id=loan.pk,
        description=f"Проценты по займу №{loan.number} за {start + dt.timedelta(days=1):%d.%m.%Y}–"
                    f"{accrue_to:%d.%m.%Y}",
        lines=[Line("6030", "DEBIT", amount, loan.currency, amount_base=base, loan_id=loan.pk),
               Line("2041", "CREDIT", amount, loan.currency, amount_base=base, loan_id=loan.pk)])
    loan.interest_accrued += amount
    loan.interest_base += base
    loan.accrued_to = accrue_to
    loan.save(update_fields=["interest_accrued", "interest_base", "accrued_to"])
    op = _op(loan, "INTEREST_ACCRUAL", amount, base, accrue_to, entry, idempotency_key, period_from=start,
             comment=data.get("comment", ""))
    _audit("loans.interest_accrued", loan, amount=amount, suggested=suggested, accrue_to=accrue_to)
    return loan, op, True


@transaction.atomic
def repay(loan_id, data: dict, idempotency_key: str):
    """Платёж по займу с явным делением: основной долг Дт 2040 / Кт деньги (LOAN_PRINCIPAL_PAY, не расход)
    и проценты Дт 2041 / Кт деньги (LOAN_INTEREST_PAY). Уплатить можно только начисленные проценты."""
    _require_ceo()
    loan, account = _locked_with_account(loan_id, data["money_account_id"])
    done = list(LoanOperation.objects.filter(batch_key=idempotency_key,
                                             kind__in=("PRINCIPAL_PAYMENT", "INTEREST_PAYMENT")))
    if done:
        return loan, done, False
    principal = _amount(data.get("principal_amount") or "0", allow_zero=True)
    interest = _amount(data.get("interest_amount") or "0", allow_zero=True)
    if principal == 0 and interest == 0:
        raise err("invalid_amount", "Укажите сумму основного долга и/или процентов")
    if principal > loan.outstanding_principal:
        raise err("exceeds_outstanding", "Погашение больше остатка основного долга")
    if interest > loan.interest_due:
        raise err("exceeds_accrued_interest", "Уплата больше начисленных процентов: сначала начислите проценты")
    paid_on = _date(data.get("paid_on"), "paid_on")
    uid, ops = current_user_id(), []
    foreign = loan.currency != BASE

    def pay(kind, op_type, code, amount, base_total, whole, suffix, text):
        # Статья списывается по стоимости, по которой возникла (доля сальдо в TJS); разницу с балансовой
        # стоимостью валюты на счёте казначейство проводит как реализованную курсовую.
        base = _share(base_total, amount, whole) if foreign else amount
        debit = Line(code, "DEBIT", amount, loan.currency, loan_id=loan.pk,
                     **({"amount_base": base} if foreign else {}))
        entry = treasury.pay_out_from_account(
            company_id=loan.company_id, actor_id=uid, money_account_id=account.pk, amount=amount,
            debit_line=debit, operation_type=op_type, entry_date=paid_on,
            idempotency_key=f"loan:{idempotency_key}:{suffix}", description=f"{text} по займу №{loan.number}",
            approved_by_id=uid, source_type=SOURCE, source_id=loan.pk)
        ops.append(_op(loan, kind, amount, base, paid_on, entry, idempotency_key, account, data.get("comment", "")))
        return base

    if principal > 0:
        loan.principal_base -= pay("PRINCIPAL_PAYMENT", "LOAN_PRINCIPAL_PAY", "2040", principal,
                                   loan.principal_base, loan.outstanding_principal, "principal",
                                   "Возврат основного долга")
        loan.principal_repaid += principal
    if interest > 0:
        loan.interest_base -= pay("INTEREST_PAYMENT", "LOAN_INTEREST_PAY", "2041", interest, loan.interest_base,
                                  loan.interest_due, "interest", "Уплата процентов")
        loan.interest_paid += interest
    loan.save(update_fields=["principal_repaid", "interest_paid", "principal_base", "interest_base"])
    _audit("loans.repayment", loan, principal=principal, interest=interest)
    return loan, ops, True
