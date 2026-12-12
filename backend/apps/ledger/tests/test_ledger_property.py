"""L-07: property-тест — после любой последовательности операций Σ Дт = Σ Кт и баланс сходится."""
from decimal import Decimal

import pytest
from django.db.models import Sum
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.adjustments.testing import approved_adjustment as aa
from apps.core.context import company_context
from apps.ledger import selectors
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import CONFIDENTIAL_NUMBER_BASE, Line, reverse_entry
from conftest import make_company, make_user

from .helpers import DAY, post, uid

pytestmark = pytest.mark.django_db

amounts = st.decimals(min_value=Decimal("0.01"), max_value=Decimal("9999999.99"), places=2)
rates = st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("99.9999"), places=4)
# (дебет, кредит) без денежных счетов: аналитики подставляются ниже
PAIRS = [("6010", "2010"), ("1210", "2010"), ("5010", "2010"), ("1200", "4010"), ("2020", "4010"),
         ("3090", "3010"), ("6050", "4030"), ("2010", "1210")]
ANALYTICS = {
    "6010": {"expense_category_id": uid()}, "2010": {"counterparty_id": uid()}, "1210": {"counterparty_id": uid()},
    "5010": {"project_id": uid(), "budget_item": "MATERIALS"},
    "1200": {"counterparty_id": uid(), "project_id": uid()}, "2020": {"counterparty_id": uid(), "project_id": uid()},
    "4010": {"counterparty_id": uid(), "project_id": uid()},
}
operation = st.tuples(st.sampled_from(PAIRS), amounts, st.sampled_from(["TJS", "USD"]), rates,
                      st.integers(min_value=1, max_value=3), st.booleans())


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ops=st.lists(operation, min_size=1, max_size=12))
def test_l07_ledger_always_balanced(db, ops):
    company = make_company(f"ООО «Свойство {uid()}»")
    ceo = make_user(company, "CEO", email=f"ceo-{uid()}@example.test")
    with company_context(company.pk, ceo.pk, "CEO"):  # команды идут в контексте своей компании (RLS)
        _run_and_check(company, ceo, ops)


def _run_and_check(company, ceo, ops):
    posted = []
    for (debit, credit), amount, currency, rate, splits, do_reverse in ops:
        # дебет одной строкой, кредит — несколькими частями (проверка округлений)
        part = (amount / splits).quantize(Decimal("0.01"))
        parts = [part] * (splits - 1) + [amount - part * (splits - 1)]
        parts = [p for p in parts if p > 0]
        kw = {} if currency == "TJS" else {"fx_rate": rate}
        if currency == "TJS":
            lines = [Line(debit, "DEBIT", amount, **ANALYTICS.get(debit, {}))]
            lines += [Line(credit, "CREDIT", p, **ANALYTICS.get(credit, {})) for p in parts]
        else:
            # эквивалент частей должен сходиться с эквивалентом целого: последняя часть — остатком
            total_base = (amount * rate).quantize(Decimal("0.01"))
            if total_base == 0:
                continue
            bases = [(p * rate).quantize(Decimal("0.01")) for p in parts[:-1]]
            bases.append(total_base - sum(bases, Decimal("0")))
            if any(b < 0 for b in bases):
                continue
            lines = [Line(debit, "DEBIT", amount, currency, amount_base=total_base, **kw,
                          **ANALYTICS.get(debit, {}))]
            lines += [Line(credit, "CREDIT", p, currency, amount_base=b, **kw, **ANALYTICS.get(credit, {}))
                      for p, b in zip(parts, bases, strict=True)]
        entry = post(company, ceo, lines, op="CORRECTION")
        posted.append(entry)
        if do_reverse:
            reverse_entry(company_id=company.pk, actor_id=ceo.pk, entry_id=entry.pk,
                          adjustment_id=aa(company, ceo),
                          idempotency_key=f"rev-{entry.pk}", reason="проверка", entry_date=DAY)

    lines_qs = EntryLine.unscoped.filter(company=company)
    total = {r["side"]: r["s"] for r in lines_qs.values("side").annotate(s=Sum("amount_base"))}
    assert total.get("DEBIT", 0) == total.get("CREDIT", 0)
    # каждая проводка сбалансирована сама по себе
    for entry in JournalEntry.unscoped.filter(company=company):
        per = {r["side"]: r["s"] for r in lines_qs.filter(entry=entry).values("side").annotate(s=Sum("amount_base"))}
        assert per["DEBIT"] == per["CREDIT"]
    # баланс: активы + расходы = обязательства + капитал + доходы
    with company_context(company.pk, ceo.pk, "CEO"):
        tb = selectors.trial_balance(company.pk)
    left = sum((r["balance"] for r in tb if r["type"] in ("ASSET", "EXPENSE")), Decimal("0"))
    right = sum((r["balance"] for r in tb if r["type"] in ("LIABILITY", "EQUITY", "INCOME")), Decimal("0"))
    assert left == right
    assert sum((r["debit"] for r in tb), Decimal("0")) == sum((r["credit"] for r in tb), Decimal("0"))
    # номера уникальны и без пропусков в каждом ряду: общий — с 1, конфиденциальный — отдельно (D-10)
    numbers = sorted(JournalEntry.unscoped.filter(company=company).values_list("number", flat=True))
    public = [n for n in numbers if n < CONFIDENTIAL_NUMBER_BASE]
    hidden = [n - CONFIDENTIAL_NUMBER_BASE for n in numbers if n >= CONFIDENTIAL_NUMBER_BASE]
    assert public == list(range(1, len(public) + 1))
    assert hidden == list(range(1, len(hidden) + 1))
