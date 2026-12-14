"""Личные взаиморасчёты директора (A3-09, T2). Только CEO; всё конфиденциально (счета 2060, 3010).

Проводки — строго по матрице `docs/ACCOUNTING_RULES.md` (раздел «Директор»), через treasury/ledger:
- DIR_INVEST            Дт деньги / Кт 3010 — личное вложение (не доход);
- DIR_INVEST_RETURN     Дт 3010 / Кт деньги — возврат вложений, не больше сальдо 3010;
- DIR_PERSONAL_EXPENSE  Дт 2060 / Кт деньги — личный расход из денег компании (не расход компании);
- DIR_SETTLE_IN         Дт деньги / Кт 2060 — директор вернул деньги компании.
- DIR_SETTLE_OUT        Дт 2060 / Кт деньги — компания вернула деньги директору (не больше кредитового сальдо 2060).
- OWNER_LOAN_RECEIVE    Дт деньги / Кт 2050 — заём собственника (не доход);
- OWNER_LOAN_REPAY      Дт 2050 / Кт деньги — возврат займа, сальдо 2050 (в TJS и в валюте) не уходит в минус;
- DIR_SALARY_ACCRUE     Дт 6020 / Кт 2030 (сотрудник = директор), не более одного начисления за месяц;
- DIR_SALARY_PAY        Дт 2030 / Кт деньги — не больше начисленного и не выплаченного;
- DIR_SALARY_OFFSET     Дт 2030 / Кт 2060 — зачёт зарплаты в счёт личных расходов, не больше остатка 2030;
- DIR_PAID_FOR_COMPANY  Дт 1210 (поставщик) / Кт 2060 — директор оплатил поставщику личными деньгами; только TJS,
  без привязки к заявке (связь с заявкой — открытый вопрос №103, до решения директора не поддерживается).
Зарплата директора в общую ведомость не входит (payroll пропускает директора: director_salary_separate).
"""
import datetime as dt
from decimal import Decimal

from django.db import connection, transaction

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.timeutils import business_today
from apps.counterparties import selectors as counterparty_selectors
from apps.expenses import selectors as expense_selectors
from apps.ledger import selectors as ledger_selectors
from apps.ledger.services import Line, post_entry
from apps.payroll import selectors as payroll_selectors
from apps.treasury import selectors as treasury_selectors
from apps.treasury import services as treasury

SOURCE = "director"
ZERO = Decimal("0.00")


def _require_ceo():
    if current_role() != "CEO":
        raise DomainError("not_found", "Не найдено", status=404)


def _serialize(company_id):
    """Команды директора одной компании выполняются по очереди: проверки «не больше сальдо» (3010, 2050, 2030)
    читают остаток книги, а блокировка денежного счёта не защищает, если две команды идут с разных счетов.
    Advisory-блокировка берётся первой и только здесь, поэтому цикла ожидания с порядком канона не образует."""
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"director:{company_id}"])


def _amount(value) -> Decimal:
    if isinstance(value, float):
        raise DomainError("invalid_amount", "Сумма — строкой или Decimal", status=422)
    try:
        amount = Decimal(str(value))
    except Exception as exc:  # noqa: BLE001 — любой неразборчивый ввод суммы
        raise DomainError("invalid_amount", "Неверная сумма", status=422) from exc
    if amount <= 0 or amount != amount.quantize(Decimal("0.01")):
        raise DomainError("invalid_amount", "Сумма должна быть положительной, не более двух знаков", status=422)
    return amount


def _date(value) -> dt.date:
    if value in (None, ""):
        return business_today()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as exc:
        raise DomainError("invalid_date", "Неверная дата", status=422) from exc


def _account(money_account_id):
    return treasury_selectors.get_account(current_company_id(), current_user_id(), money_account_id)


def _audit(event, entry, data):
    audit.record(event, company_id=current_company_id(), actor_id=current_user_id(), object_type="journal_entry",
                 object_id=str(entry.pk), data=data)


KINDS = {
    "contribution": ("DIR_INVEST", "IN", "3010", "Личное вложение директора"),
    "contribution_return": ("DIR_INVEST_RETURN", "OUT", "3010", "Возврат личных вложений директору"),
    "personal_expense": ("DIR_PERSONAL_EXPENSE", "OUT", "2060", "Личный расход директора за счёт компании"),
    "repayment_to_company": ("DIR_SETTLE_IN", "IN", "2060", "Директор вернул деньги компании"),
    "settlement_to_director": ("DIR_SETTLE_OUT", "OUT", "2060", "Компания вернула деньги директору"),
    "owner_loan": ("OWNER_LOAN_RECEIVE", "IN", "2050", "Заём собственника"),
    "owner_loan_repayment": ("OWNER_LOAN_REPAY", "OUT", "2050", "Возврат займа собственнику"),
}
# Пассивные счета, сальдо которых после выплаты не может стать отрицательным (в TJS и в валюте счёта).
NON_NEGATIVE = {
    "DIR_INVEST_RETURN": ("3010", "exceeds_contributions", "Возврат больше суммы личных вложений (сальдо 3010)"),
    "OWNER_LOAN_REPAY": ("2050", "exceeds_owner_loans", "Возврат больше непогашенного займа собственника (2050)"),
    # 2060 активно-пассивный: компания возвращает директору только то, что ему должна (кредитовое сальдо 2060);
    # возврат сверх долга превратил бы его в задолженность директора — это не возврат, а выдача (не утверждено).
    "DIR_SETTLE_OUT": ("2060", "exceeds_company_debt_to_director",
                       "Возврат больше задолженности компании перед директором (сальдо 2060)"),
}


@transaction.atomic
def register(kind: str, data: dict, idempotency_key: str):
    """Одна операция = одна сбалансированная конфиденциальная проводка. Повтор с тем же ключом — та же проводка;
    тот же ключ с другим телом — 409 (ledger.IdempotencyConflict)."""
    _require_ceo()
    op, direction, code, title = KINDS[kind]
    company_id, actor_id = current_company_id(), current_user_id()
    _serialize(company_id)
    acc = _account(data["money_account_id"])
    amount = _amount(data["amount"])
    on = _date(data.get("operation_date"))
    basis = (data.get("basis") or "").strip()
    if not basis:
        raise DomainError("basis_required", "Укажите основание операции", status=422)
    key = f"director:{kind}:{idempotency_key}"
    description = f"{title}: {basis}"
    # D-53: повтор с тем же ключом возвращает исходную проводку, предел по сальдо проверяется только при первом
    # проведении (после позднейших операций сальдо иное). Конфликт тела по-прежнему ловит ledger (409).
    replay = ledger_selectors.entry_by_idempotency_key(company_id, key) is not None
    if direction == "IN":
        entry = treasury.receive_to_account(
            company_id=company_id, actor_id=actor_id, money_account_id=acc.pk, amount=amount, operation_type=op,
            entry_date=on, idempotency_key=key, description=description, source_type=SOURCE,
            credit_line=Line(code, "CREDIT", amount, acc.currency), is_confidential=True)
    else:
        entry = treasury.pay_out_from_account(
            company_id=company_id, actor_id=actor_id, money_account_id=acc.pk, amount=amount,
            debit_line=Line(code, "DEBIT", amount, acc.currency), operation_type=op, entry_date=on,
            idempotency_key=key, description=description, source_type=SOURCE, is_confidential=True)
        if op in NON_NEGATIVE and not replay:
            code_, err_code, message = NON_NEGATIVE[op]
            if _credit_balance_negative(company_id, code_, acc.currency):
                raise DomainError(err_code, message, status=422)
    if replay:
        return entry
    _audit(f"director.{kind}", entry, {"operation_type": op, "amount": str(amount), "currency": acc.currency,
                                       "money_account_id": str(acc.pk), "basis": basis})
    return entry


def _credit_balance_negative(company_id, code, currency=None) -> bool:
    bal = ledger_selectors.account_balance(company_id, code)
    if bal.amount_base < ZERO:
        return True
    return currency is not None and bal.amount_by_currency.get(currency, ZERO) < ZERO


def _director():
    emp = payroll_selectors.director_employee()
    if emp is None:
        raise DomainError("director_employee_missing",
                          "Нет карточки сотрудника генерального директора (payroll)", status=422)
    return emp


def _salary_left(company_id, emp) -> Decimal:
    return ledger_selectors.account_balance(company_id, "2030", employee_id=emp.pk).amount_base


def _period(value) -> dt.date:
    try:
        on = value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise DomainError("invalid_period", "Период — первое число месяца (YYYY-MM-01)", status=422) from exc
    if on.day != 1:
        raise DomainError("invalid_period", "Период — первое число месяца (YYYY-MM-01)", status=422)
    return on


def _basis(data):
    basis = (data.get("basis") or "").strip()
    if not basis:
        raise DomainError("basis_required", "Укажите основание операции", status=422)
    return basis


@transaction.atomic
def accrue_salary(data: dict, idempotency_key: str):
    """DIR_SALARY_ACCRUE Дт 6020 / Кт 2030 (сотрудник = директор), TJS. Ключ проводки — период: второе начисление
    за тот же месяц с другой суммой — 409, с той же — та же проводка (защита от повторного начисления).
    Исправление — только сторно через корректировку."""
    _require_ceo()
    company_id, actor_id = current_company_id(), current_user_id()
    _serialize(company_id)
    emp, amount, period, basis = _director(), _amount(data["amount"]), _period(data["period"]), _basis(data)
    on = _date(data.get("operation_date"))
    cat = expense_selectors.category_by_code("OFFICE_SALARY")  # та же категория, что у ведомости офиса (6020)
    if cat is None:
        raise DomainError("category_missing", "Нет категории расходов «Зарплата офиса»", status=422)
    entry = post_entry(
        company_id=company_id, actor_id=actor_id, operation_type="DIR_SALARY_ACCRUE", entry_date=on,
        idempotency_key=f"director:salary_accrual:{period.isoformat()}",
        description=f"Начисление зарплаты директора за {period:%m.%Y}: {basis}", source_type=SOURCE,
        is_confidential=True, lines=[Line("6020", "DEBIT", amount, employee_id=emp.pk, expense_category_id=cat.pk),
                                     Line("2030", "CREDIT", amount, employee_id=emp.pk)])
    _audit("director.salary_accrual", entry, {"amount": str(amount), "period": period.isoformat(), "basis": basis,
                                              "client_key": idempotency_key})
    return entry


@transaction.atomic
def pay_salary(data: dict, idempotency_key: str):
    """DIR_SALARY_PAY Дт 2030 / Кт деньги: не больше начисленного и не выплаченного (сальдо 2030 директора)."""
    _require_ceo()
    company_id, actor_id = current_company_id(), current_user_id()
    _serialize(company_id)
    emp, amount, basis = _director(), _amount(data["amount"]), _basis(data)
    acc = _account(data["money_account_id"])
    if acc.currency != "TJS":
        raise DomainError("currency_not_supported", "Зарплата директора выплачивается в TJS", status=422)
    entry = treasury.pay_out_from_account(
        company_id=company_id, actor_id=actor_id, money_account_id=acc.pk, amount=amount,
        debit_line=Line("2030", "DEBIT", amount, acc.currency, employee_id=emp.pk), operation_type="DIR_SALARY_PAY",
        entry_date=_date(data.get("operation_date")), idempotency_key=f"director:salary_pay:{idempotency_key}",
        description=f"Выплата зарплаты директора: {basis}", source_type=SOURCE, is_confidential=True)
    if _salary_left(company_id, emp) < ZERO:
        raise DomainError("exceeds_salary_due", "Выплата больше начисленной и не выплаченной зарплаты", status=422)
    _audit("director.salary_payout", entry, {"amount": str(amount), "money_account_id": str(acc.pk), "basis": basis})
    return entry


@transaction.atomic
def offset_salary(data: dict, idempotency_key: str):
    """DIR_SALARY_OFFSET Дт 2030 / Кт 2060 — зачёт зарплаты в счёт личных расходов, по решению CEO."""
    _require_ceo()
    company_id, actor_id = current_company_id(), current_user_id()
    _serialize(company_id)
    emp, amount, basis = _director(), _amount(data["amount"]), _basis(data)
    entry = post_entry(
        company_id=company_id, actor_id=actor_id, operation_type="DIR_SALARY_OFFSET",
        entry_date=_date(data.get("operation_date")), idempotency_key=f"director:salary_offset:{idempotency_key}",
        description=f"Зачёт зарплаты директора в счёт личных расходов: {basis}", source_type=SOURCE,
        is_confidential=True, lines=[Line("2030", "DEBIT", amount, employee_id=emp.pk), Line("2060", "CREDIT", amount)])
    if _salary_left(company_id, emp) < ZERO:
        raise DomainError("exceeds_salary_due", "Зачёт больше начисленной и не выплаченной зарплаты", status=422)
    _audit("director.salary_offset", entry, {"amount": str(amount), "basis": basis})
    return entry


@transaction.atomic
def pay_for_company(data: dict, idempotency_key: str):
    """DIR_PAID_FOR_COMPANY Дт 1210 (поставщик) / Кт 2060: аванс поставщику, оплаченный личными деньгами директора.
    Расход признаётся отдельно по проверенному документу (канон §9.2). Только TJS. Привязка к заявке не
    поддерживается до решения директора (вопрос №103): иначе оплата не попала бы в оплаченное/резерв заявки."""
    _require_ceo()
    if data.get("payment_request_id"):
        raise DomainError("not_supported", "Привязка к заявке ждёт решения директора (вопрос №103)", status=422)
    company_id, actor_id = current_company_id(), current_user_id()
    _serialize(company_id)
    amount, basis = _amount(data["amount"]), _basis(data)
    supplier = counterparty_selectors.get_supplier(data["supplier_id"])
    if supplier is None:
        raise DomainError("supplier_not_found", "Поставщик не найден", status=422)
    entry = post_entry(
        company_id=company_id, actor_id=actor_id, operation_type="DIR_PAID_FOR_COMPANY",
        entry_date=_date(data.get("operation_date")), idempotency_key=f"director:paid_for_company:{idempotency_key}",
        description=f"Директор оплатил поставщику личными средствами: {basis}", source_type=SOURCE,
        is_confidential=True, lines=[Line("1210", "DEBIT", amount, counterparty_id=supplier.pk),
                                     Line("2060", "CREDIT", amount)])
    _audit("director.paid_for_company", entry, {"amount": str(amount), "supplier_id": str(supplier.pk), "basis": basis})
    return entry
