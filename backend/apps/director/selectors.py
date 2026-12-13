"""Чтение взаиморасчётов директора. Только CEO (для остальных — 404 ещё в сервисе/представлении)."""
from apps.core.context import current_company_id
from apps.ledger import selectors as ledger_selectors

from .services import KINDS, _require_ceo

OPERATION_TYPES = sorted({op for op, *_ in KINDS.values()} | {
    "DIR_PAID_FOR_COMPANY", "DIR_SETTLE_OUT", "DIR_SALARY_ACCRUE", "DIR_SALARY_PAY", "DIR_SALARY_OFFSET"})


def summary():
    """Сальдо 2060 (+ компания должна директору / − директор должен компании), 2050, 3010 — в TJS."""
    _require_ceo()
    company_id = current_company_id()

    def credit_balance(code):  # пассив/капитал: естественный знак — кредитовое сальдо положительно
        return ledger_selectors.account_balance(company_id, code).amount_base

    return {"settlements_2060": credit_balance("2060"), "owner_loans_2050": credit_balance("2050"),
            "contributions_3010": credit_balance("3010")}


def operations(date_from=None, date_to=None):
    _require_ceo()
    qs = ledger_selectors.journal(current_company_id(), date_from=date_from, date_to=date_to)
    return qs.filter(operation_type__in=OPERATION_TYPES)
