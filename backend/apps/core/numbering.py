from django.db import connection, transaction

from .context import current_company_id
from .ids import uuid7


def next_number(key: str, year: int = 0, company_id=None) -> int:
    """Следующий номер без пропусков внутри транзакции вызывающей команды (атомарный upsert)."""
    company_id = company_id or current_company_id()
    if company_id is None:
        raise ValueError("next_number: не задана компания")
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            """
            INSERT INTO core_sequence (id, company_id, key, year, value) VALUES (%s, %s, %s, %s, 1)
            ON CONFLICT (company_id, key, year) DO UPDATE SET value = core_sequence.value + 1
            RETURNING value
            """,
            [uuid7(), company_id, key, year],
        )
        return cur.fetchone()[0]
