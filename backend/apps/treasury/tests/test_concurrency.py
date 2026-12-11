"""T-34 / T-05: одновременные списания с одного счёта. Реальные параллельные соединения PostgreSQL."""
import threading
import uuid

import pytest
from django.db import connection

from apps.core.rls import rls_context
from apps.ledger.exceptions import InsufficientFunds
from apps.ledger.models import JournalEntry
from apps.ledger.services import business_today
from apps.treasury import services

from .conftest import D, bal, fund, key, make_accounts

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


def run_parallel(workers):
    """Запускает функции одновременно, каждую в своём потоке и соединении. Возвращает результаты/исключения."""
    barrier = threading.Barrier(len(workers))
    results = [None] * len(workers)

    def target(i, fn):
        try:
            barrier.wait(timeout=10)
            results[i] = fn()
        except Exception as exc:  # noqa: BLE001 — результат проверяется в тесте
            results[i] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=target, args=(i, fn)) for i, fn in enumerate(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads)
    return results


def test_t34_two_concurrent_payments_only_one_passes(company, users):
    acc = make_accounts(company, users)
    ceo, cashier = users["CEO"], users["CASHIER"]
    fund(ceo, acc.office, "100.00")

    def pay():
        with rls_context(company.pk, cashier.pk, "CASHIER"):
            return services.pay_from_account(
                company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk, amount=D("70.00"),
                counterparty_id=uuid.uuid4(), payment_request_id=uuid.uuid4(), operation_type="PAY_CASHIER",
                entry_date=business_today(), idempotency_key=key())

    results = run_parallel([pay, pay])
    ok = [r for r in results if isinstance(r, JournalEntry)]
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(ok) == 1, results
    assert len(failed) == 1 and isinstance(failed[0], InsufficientFunds), results
    assert bal(acc.office) == D("30.00")  # остаток не отрицательный, списание ровно одно
    assert JournalEntry.unscoped.filter(company=company, operation_type="PAY_CASHIER").count() == 1


def test_t34_same_idempotency_key_concurrently_posts_once(company, users):
    acc = make_accounts(company, users)
    ceo, cashier = users["CEO"], users["CASHIER"]
    fund(ceo, acc.office, "1000.00")
    k, cp, req = key(), uuid.uuid4(), uuid.uuid4()

    def pay():
        with rls_context(company.pk, cashier.pk, "CASHIER"):
            return services.pay_from_account(
                company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk, amount=D("70.00"),
                counterparty_id=cp, payment_request_id=req, operation_type="PAY_CASHIER",
                entry_date=business_today(), idempotency_key=k)

    results = run_parallel([pay, pay, pay])
    assert all(isinstance(r, JournalEntry) for r in results), results
    assert len({r.pk for r in results}) == 1  # двойной клик: одна проводка
    assert bal(acc.office) == D("930.00")


def test_t34_concurrent_transfer_send_and_payment(company, users):
    """Передача и оплата одновременно с одной кассы на общую сумму больше остатка: проходит только одна."""
    acc = make_accounts(company, users)
    ceo, cashier = users["CEO"], users["CASHIER"]
    fund(ceo, acc.office, "100.00")
    with rls_context(company.pk, cashier.pk, "CASHIER"):
        t = services.create_transfer(company_id=company.pk, actor_id=cashier.pk, from_account_id=acc.office.pk,
                                     to_account_id=acc.bank.pk, amount=D("80.00"), purpose="В банк",
                                     idempotency_key=key())
        services.get_transit_account(company.pk, "TJS")

    def send():
        with rls_context(company.pk, cashier.pk, "CASHIER"):
            return services.send_transfer(company_id=company.pk, actor_id=cashier.pk, transfer_id=t.pk,
                                          idempotency_key=key())

    def pay():
        with rls_context(company.pk, cashier.pk, "CASHIER"):
            return services.pay_from_account(
                company_id=company.pk, actor_id=cashier.pk, money_account_id=acc.office.pk, amount=D("60.00"),
                counterparty_id=uuid.uuid4(), payment_request_id=uuid.uuid4(), operation_type="PAY_CASHIER",
                entry_date=business_today(), idempotency_key=key())

    results = run_parallel([send, pay])
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(failed) == 1 and isinstance(failed[0], InsufficientFunds), results
    assert bal(acc.office) in (D("20.00"), D("40.00"))


def test_t34_concurrent_double_send_posts_once(company, users):
    acc = make_accounts(company, users)
    ceo, cashier = users["CEO"], users["CASHIER"]
    fund(ceo, acc.office, "500.00")
    with rls_context(company.pk, cashier.pk, "CASHIER"):
        t = services.create_transfer(company_id=company.pk, actor_id=cashier.pk, from_account_id=acc.office.pk,
                                     to_account_id=acc.bank.pk, amount=D("200.00"), purpose="В банк",
                                     idempotency_key=key())
        services.get_transit_account(company.pk, "TJS")

    def send():
        with rls_context(company.pk, cashier.pk, "CASHIER"):
            return services.send_transfer(company_id=company.pk, actor_id=cashier.pk, transfer_id=t.pk,
                                          idempotency_key=key())

    results = run_parallel([send, send])
    assert sum(1 for r in results if isinstance(r, Exception)) == 1, results
    assert bal(acc.office) == D("300.00")
    assert JournalEntry.unscoped.filter(company=company, operation_type="TRANSFER_SEND").count() == 1
