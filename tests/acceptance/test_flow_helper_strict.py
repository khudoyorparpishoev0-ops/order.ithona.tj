"""AGENT-02 (замечание к A5-01): book_is_balanced не проходит на пустой книге и проверяет ожидаемые проводки."""

import pytest

from .flow import Flow, book_is_balanced, ledger_ops

pytestmark = pytest.mark.django_db


def test_empty_book_is_not_accepted(company):
    with pytest.raises(AssertionError, match="нет ни одной проводки"):
        book_is_balanced(company)


def test_expected_operation_counts_are_enforced(company, users, api_client_for):
    flow = Flow(company, users, api_client_for)
    ops = dict(ledger_ops(company))
    assert ops, "мир теста создаёт начальные остатки"
    assert book_is_balanced(company, expect=ops)
    op = next(iter(ops))
    with pytest.raises(AssertionError, match="количество проводок"):
        book_is_balanced(company, expect={op: ops[op] + 1})
    with pytest.raises(AssertionError, match="количество проводок"):
        book_is_balanced(company, expect={"PAY_CASHIER": 1})
    assert flow.company is company
