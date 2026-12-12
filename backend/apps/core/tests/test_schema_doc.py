"""docs/DATABASE_SCHEMA.md §9.3 описывает каждую фактическую таблицу базы (документ — под схему)."""
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.db import connection

pytestmark = pytest.mark.django_db
DOC = Path(settings.BASE_DIR).parent / "docs" / "DATABASE_SCHEMA.md"


def test_every_table_is_described_in_schema_catalog():
    with connection.cursor() as cur:
        cur.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind = 'r'")
        tables = {r[0] for r in cur.fetchall()}
    text = DOC.read_text(encoding="utf-8")
    catalog = text.split("### 9.3. Каталог таблиц", 1)[1]
    described = set(re.findall(r"^#### `([a-z0-9_]+)`", catalog, flags=re.M))
    assert tables - described == set(), "не описаны в DATABASE_SCHEMA.md §9.3 (manage.py db_schema_doc)"
    assert described - tables == set(), "описаны, но отсутствуют в базе"
