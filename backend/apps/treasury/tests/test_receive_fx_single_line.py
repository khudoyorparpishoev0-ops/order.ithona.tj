"""D-54: поступление в валюте с одной кредитовой строкой без курса — курс из справочника, эквивалент у обеих строк."""
import uuid

from apps.ledger.models import EntryLine
from apps.ledger.services import Line
from apps.treasury import fx, services
from apps.treasury.tests.conftest import D, as_user
from conftest import TEST_TODAY


def test_single_foreign_credit_line_takes_reference_rate(company, users, acc):
    ceo = users["CEO"]
    with as_user(ceo):
        fx.record_rate(company_id=company.pk, actor_id=ceo.pk, currency="USD", rate=D("10.00"), rate_date=TEST_TODAY)
        e = services.receive_to_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home_usd.pk, amount=D("12.34"),
            credit_line=Line("2050", "CREDIT", D("12.34"), "USD"), operation_type="OWNER_LOAN_RECEIVE",
            entry_date=TEST_TODAY, idempotency_key=f"t-{uuid.uuid4()}", description="Заём (тест)")
    lines = {ln.account_code: ln.amount_base for ln in EntryLine.unscoped.filter(entry=e)}
    assert lines == {"1010": D("123.40"), "2050": D("123.40")}
