"""Личные взаиморасчёты директора (A3-09, T2). Только CEO; всё конфиденциально (счета 2060, 3010).

Проводки — строго по матрице `docs/ACCOUNTING_RULES.md` (раздел «Директор»), через treasury/ledger:
- DIR_INVEST            Дт деньги / Кт 3010 — личное вложение (не доход);
- DIR_INVEST_RETURN     Дт 3010 / Кт деньги — возврат вложений, не больше сальдо 3010;
- DIR_PERSONAL_EXPENSE  Дт 2060 / Кт деньги — личный расход из денег компании (не расход компании);
- DIR_SETTLE_IN         Дт деньги / Кт 2060 — директор вернул деньги компании.
Зарплата директора, оплата директором расходов компании (Дт 1210 / Кт 2060) и займы собственника (2050) —
в следующих итерациях (связаны с payroll/requests/loans).
"""
import datetime as dt
from decimal import Decimal

from django.db import transaction

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_company_id, current_role, current_user_id
from apps.core.timeutils import business_today
from apps.ledger import selectors as ledger_selectors
from apps.ledger.services import Line
from apps.treasury import selectors as treasury_selectors
from apps.treasury import services as treasury

SOURCE = "director"
ZERO = Decimal("0.00")


def _require_ceo():
    if current_role() != "CEO":
        raise DomainError("not_found", "Не найдено", status=404)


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
}


@transaction.atomic
def register(kind: str, data: dict, idempotency_key: str):
    """Одна операция = одна сбалансированная конфиденциальная проводка. Повтор с тем же ключом — та же проводка;
    тот же ключ с другим телом — 409 (ledger.IdempotencyConflict)."""
    _require_ceo()
    op, direction, code, title = KINDS[kind]
    company_id, actor_id = current_company_id(), current_user_id()
    acc = _account(data["money_account_id"])
    amount = _amount(data["amount"])
    on = _date(data.get("operation_date"))
    basis = (data.get("basis") or "").strip()
    if not basis:
        raise DomainError("basis_required", "Укажите основание операции", status=422)
    key = f"director:{kind}:{idempotency_key}"
    description = f"{title}: {basis}"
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
        if op == "DIR_INVEST_RETURN" and ledger_selectors.account_balance(company_id, "3010").amount_base < ZERO:
            raise DomainError("exceeds_contributions", "Возврат больше суммы личных вложений (сальдо 3010)",
                              status=422)
    _audit(f"director.{kind}", entry, {"operation_type": op, "amount": str(amount), "currency": acc.currency,
                                       "money_account_id": str(acc.pk), "basis": basis})
    return entry
