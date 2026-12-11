import datetime as dt
import uuid
from decimal import Decimal

from apps.ledger.services import Line, post_entry

D = Decimal
DAY = dt.date(2026, 12, 10)


def uid():
    return uuid.uuid4()


def simple_lines(amount="100.00", counterparty=None, category=None):
    """Дт 6010 (админрасход) / Кт 2010 (поставщик) — без денежных счетов."""
    return [
        Line("6010", "DEBIT", D(amount), expense_category_id=category or uid()),
        Line("2010", "CREDIT", D(amount), counterparty_id=counterparty or uid()),
    ]


def post(company, actor, lines=None, key=None, op="EXPENSE_RECOGNIZE", entry_date=DAY, **kw):
    return post_entry(company_id=company.pk, actor_id=actor.pk, operation_type=op, entry_date=entry_date,
                      lines=lines or simple_lines(), idempotency_key=key or f"k-{uid()}", **kw)
