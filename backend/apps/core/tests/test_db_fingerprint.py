"""Отпечаток базы для учений восстановления: совпадает сам с собой и ловит расхождение."""
import json

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.management.commands.db_fingerprint import fingerprint

pytestmark = pytest.mark.db_owner("сверка копии выполняется ролью-владельцем (видит все строки)")


@pytest.mark.django_db
def test_fingerprint_matches_itself_and_detects_row_count_change(tmp_path, company, capsys):
    fp = fingerprint()
    assert fp["unbalanced_entries"] == 0 and fp["tables"]["core_company"] >= 1
    src = tmp_path / "fp.json"
    src.write_text(json.dumps(fp), encoding="utf-8")
    call_command("db_fingerprint", compare=str(src))
    assert "FINGERPRINT_OK" in capsys.readouterr().out
    fp["tables"]["core_company"] += 1
    src.write_text(json.dumps(fp), encoding="utf-8")
    with pytest.raises(CommandError, match="FINGERPRINT_MISMATCH"):
        call_command("db_fingerprint", compare=str(src))
