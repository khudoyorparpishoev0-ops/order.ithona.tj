"""STAGE 3 §34 (AGENT-05): пробелы покрытия импорта 2026 — только вымышленные данные.

1) Откат: сбой ПОСЛЕ замены источника остатков (на записи ключей) откатывает всё — источник остаётся
   PROVISIONAL, исторических проводок нет, пакет не подтверждён, операции 2027 не тронуты.
2) Курсы: пересчёт USD в TJS с округлением ROUND_HALF_UP до копейки, источник курса обязателен.
"""
from decimal import Decimal as D

import pytest

from apps.importer import services as imp
from apps.importer.models import ImportBatch, ImportKey
from apps.importer.tests.test_batches import MAP, backup_store, confirm, create, csv, world  # noqa: F401
from apps.importer.tests.test_importer import ACCOUNTS, BANK_USD, OFFICE, _run, _csv
from apps.ledger.models import JournalEntry
from apps.ledger.services import opening_source_state
from apps.treasury.tests.conftest import acc, bal  # noqa: F401


class Boom(Exception):
    pass


@pytest.mark.django_db
def test_failure_after_switch_rolls_back_everything(world, ceo, company, monkeypatch):  # noqa: F811
    office = world["acc"].office
    batch = create(ceo, csv(world))
    before = JournalEntry.unscoped.filter(company=company).count()
    hist_before = JournalEntry.unscoped.filter(company=company, is_historical=True).count()

    def boom(*a, **k):
        raise Boom("сбой записи ключей")

    monkeypatch.setattr(ImportKey.objects, "bulk_create", boom)
    with pytest.raises(Boom):
        confirm(ceo, batch)
    batch = ImportBatch.unscoped.get(pk=batch.pk)
    assert batch.status == "PREVIEWED" and batch.confirmed_by_id is None
    assert JournalEntry.unscoped.filter(company=company).count() == before
    assert JournalEntry.unscoped.filter(company=company, is_historical=True).count() == hist_before == 0
    state = opening_source_state(company.pk)
    assert state["mode"] == "PROVISIONAL" and state["invariant_ok"]
    assert bal(office) == D("1000.00") and not ImportKey.unscoped.exists()

    monkeypatch.undo()  # после устранения сбоя тот же пакет подтверждается штатно
    assert confirm(ceo, batch).status == "CONFIRMED"
    assert opening_source_state(company.pk)["mode"] == "HISTORICAL" and bal(office) == D("1000.00")


def test_usd_rate_rounds_half_up_and_line_carries_rate_and_source():
    # 123.45 USD × 10.94985 = 1351.7589… → 1351.76; 0.05 × 10.1 = 0.505 → 0.51 (HALF_UP, не банковское)
    rows, p = _run(_csv(f"2026-01-01;OPENING;123.45;USD;{BANK_USD};10.94985;OST-1;;NBT;",
                        f"2026-01-01;OPENING;0.05;USD;{BANK_USD};10.1;OST-2;;ACTUAL_DEAL;"))
    assert p["ok"], p["errors"]
    bases = []
    for e in p["historical_entries"]:
        usd = [ln for ln in e["lines"] if ln["currency"] == "USD"]
        tjs = [ln for ln in e["lines"] if ln["currency"] == "TJS"]
        assert len(usd) == 1 and len(tjs) == 1 and usd[0]["fx_rate_source"] in ("NBT", "ACTUAL_DEAL")
        bases.append(D(tjs[0]["amount"]))
    assert bases == [D("1351.76"), D("0.51")]
    assert p["closing_by_account"] == {BANK_USD: "123.50"}  # остаток в валюте счёта, не в TJS


@pytest.mark.parametrize("line,code", [
    (f"2026-01-01;OPENING;10.00;USD;{BANK_USD};10.9;OST-1;;;", "fx_rate_source_required"),
    (f"2026-01-01;OPENING;10.00;USD;{BANK_USD};0;OST-1;;NBT;", "fx_rate_required"),
])
def test_usd_without_valid_rate_or_source_blocks_package(line, code):
    rows, p = _run(_csv(f"2026-01-01;OPENING;10.00;TJS;{OFFICE};;OST;", line))
    assert not p["ok"] and p["historical_entries"] == []
    assert code in {c for _, c in p["errors"]}, p["errors"]
