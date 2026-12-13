"""Закрытие года (YEAR_CLOSE → 3020), переоценка при закрытии месяца, проверка резервной копии, API замены
источника остатков и утверждения сверки истории. Данные вымышленные."""
import datetime as dt
import json
import uuid

import pytest

from apps.ledger import hooks, selectors
from apps.ledger.backup_check import verify_backup
from apps.ledger.exceptions import BackupNotVerified, PeriodCloseBlocked, PeriodClosed
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import Line, close_period, opening_source_state, reopen_period
from apps.ledger.testing import make_backup
from apps.ledger.tests.helpers import D, post, simple_lines, uid
from apps.ledger.tests.test_opening import SUPPLIER, backup_store, history, provisional, switch  # noqa: F401
from apps.treasury import fx
from apps.treasury import services as treasury
from apps.treasury.models import FxRevaluation
from apps.treasury.tests.conftest import acc, as_user, bal, key  # noqa: F401

pytestmark = pytest.mark.django_db
from conftest import TEST_TODAY  # noqa: E402

TODAY = TEST_TODAY  # D-34: бизнес-дата управляемых часов прогона (conftest.BUSINESS_CLOCK)
MONTH = TODAY.replace(day=1)
PREV = (MONTH - dt.timedelta(days=1)).replace(day=1)
PREV_END = MONTH - dt.timedelta(days=1)
CUSTOMER, PROJECT = uuid.uuid4(), uuid.uuid4()


def close(user, start, period_type="MONTH"):
    with as_user(user):
        return close_period(company_id=user.company_id, actor_id=user.pk, period_type=period_type, start_date=start)


def balances(company, on_date):
    return {r["code"]: r["balance"] for r in selectors.trial_balance(company.pk, on_date)}


def year_close_entries(company, year=2025):
    return JournalEntry.unscoped.filter(company=company, operation_type="YEAR_CLOSE", fiscal_year=year,
                                        reversal_of__isnull=True)


def test_year_close_moves_result_to_3020_and_carries_balances(company, ceo, users):
    category = uid()
    with as_user(ceo):
        post(company, ceo, simple_lines("100.00", category=category), entry_date=dt.date(2025, 3, 5))
        post(company, ceo, op="REVENUE_ACCEPT", entry_date=dt.date(2025, 5, 20), lines=[
            Line("1200", "DEBIT", D("500.00"), counterparty_id=CUSTOMER, project_id=PROJECT),
            Line("4010", "CREDIT", D("500.00"), counterparty_id=CUSTOMER, project_id=PROJECT)])
        post(company, ceo, op="OPENING_BALANCE", entry_date=dt.date(2025, 1, 1), lines=[
            Line("1200", "DEBIT", D("200.00"), counterparty_id=CUSTOMER, project_id=PROJECT),
            Line("3090", "CREDIT", D("200.00"))])
    for m in range(1, 13):
        close(ceo, dt.date(2025, m, 1))
    year = close(ceo, dt.date(2025, 1, 1), "YEAR")
    assert year.status == "CLOSED"
    entry = year_close_entries(company).get()
    assert (entry.entry_date, entry.status, entry.is_confidential, entry.source_type) == (
        dt.date(2025, 12, 31), "POSTED", True, "fiscal_year")
    lines = sorted((ln.account_code, ln.side, ln.amount_base) for ln in EntryLine.unscoped.filter(entry=entry))
    assert lines == [("3020", "CREDIT", D("600.00")), ("3090", "DEBIT", D("200.00")),
                     ("4010", "DEBIT", D("500.00")), ("6010", "CREDIT", D("100.00"))]
    closed_line = EntryLine.unscoped.get(entry=entry, account_code="6010")
    assert closed_line.expense_category_id == category  # счета результата обнуляются в каждом разрезе аналитики
    with as_user(ceo):
        end, start = balances(company, dt.date(2025, 12, 31)), balances(company, dt.date(2026, 1, 1))
        assert selectors.account_balance(company.pk, "6010", expense_category_id=category).amount_base == D("0.00")
    assert end == start  # остатки на начало года = остаткам на конец предыдущего (журнал сквозной)
    assert (end["4010"], end["6010"], end["3090"], end["3020"]) == (D("0.00"), D("0.00"), D("0.00"), D("600.00"))
    assert (end["1200"], end["2010"]) == (D("700.00"), D("100.00"))  # активы и обязательства перенесены без изменений
    assert sum(v for k, v in end.items() if k[0] == "1") == sum(v for k, v in end.items() if k[0] in "23")

    with as_user(ceo), pytest.raises(PeriodClosed):  # обычная проводка в закрытом году невозможна
        post(company, ceo, simple_lines(), entry_date=dt.date(2025, 12, 31))
    assert hooks.reversal_block_reason(entry)  # закрывающую проводку нельзя сторнировать корректировкой
    assert close(ceo, dt.date(2025, 1, 1), "YEAR").pk == year.pk  # повторное закрытие — без второй проводки
    assert year_close_entries(company).count() == 1

    # переоткрытие → исправление → повторное закрытие: прежняя проводка сторнируется, новая считает заново
    with as_user(ceo):
        dec = close(ceo, dt.date(2025, 12, 1))
        reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=year.pk, reason="Не учтён расход")
        reopen_period(company_id=company.pk, actor_id=ceo.pk, period_id=dec.pk, reason="Не учтён расход")
        post(company, ceo, simple_lines("40.00"), entry_date=dt.date(2025, 12, 30))
    close(ceo, dt.date(2025, 12, 1))
    close(ceo, dt.date(2025, 1, 1), "YEAR")
    assert sorted(year_close_entries(company).values_list("status", flat=True)) == ["POSTED", "REVERSED"]
    with as_user(ceo):
        end = balances(company, dt.date(2025, 12, 31))
    assert (end["3020"], end["6010"], end["4010"]) == (D("560.00"), D("0.00"), D("0.00"))
    with as_user(users["ACCOUNTANT"]):  # результат года скрыт от остальных ролей
        assert selectors.account_balance(company.pk, "3020").amount_base == D("0.00")
    assert not JournalEntry.unscoped.filter(company=company, fiscal_year=2025, is_confidential=False,
                                            operation_type__in=["YEAR_CLOSE", "REVERSAL"]).exists()


def test_year_2026_is_not_closed_on_provisional_balances(company, ceo, users, acc):  # noqa: F811
    from apps.ledger.periods import builtin_checks

    provisional(ceo, company, acc.office)
    issues = builtin_checks(company.pk, "YEAR", dt.date(2026, 1, 1), dt.date(2026, 12, 31))
    assert "opening_source_provisional" in {i.code for i in issues if i.blocking}
    switch(ceo, company, history(acc.office))
    issues = builtin_checks(company.pk, "YEAR", dt.date(2026, 1, 1), dt.date(2026, 12, 31))
    assert "opening_source_provisional" not in {i.code for i in issues}


def test_month_close_revalues_currency_even_on_reconciled_day(company, ceo, users, acc):  # noqa: F811
    with as_user(ceo):
        treasury.set_opening_balance(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home_usd.pk,
                                     amount=D("100.00"), entry_date=PREV_END, idempotency_key=key(),
                                     fx_rate=D("10.00"))
        treasury.reconcile_cash(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home_usd.pk,
                                day=PREV_END, actual=D("100.00"), idempotency_key=key())  # день счёта закрыт
    with pytest.raises(PeriodCloseBlocked) as exc:
        close(ceo, PREV)
    assert [i["code"] for i in exc.value.details["issues"]] == ["fx_rate_missing"]
    with as_user(ceo):
        fx.record_rate(company_id=company.pk, actor_id=ceo.pk, currency="USD", rate=D("10.80"),
                       rate_date=PREV_END - dt.timedelta(days=1))
        from apps.ledger.services import close_check

        issues = {i.code: i for i in close_check(company_id=company.pk, period_type="MONTH", start_date=PREV)}
    assert issues["fx_rate_stale"].blocking is False
    period = close(ceo, PREV)
    assert period.status == "CLOSED"
    rev = FxRevaluation.unscoped.get(company=company)
    assert (rev.trigger, rev.as_of, rev.gain_total, rev.rate) == ("PERIOD_CLOSE", PREV_END, D("80.00"), D("10.8"))
    entry = JournalEntry.unscoped.get(company=company, operation_type="FX_REVAL_GAIN")
    assert entry.entry_date == PREV_END
    assert (bal(acc.home_usd), bal(acc.home_usd, base=True)) == (D("100.00"), D("1080.00"))
    with as_user(ceo), pytest.raises(PeriodClosed):  # движение денег в закрытом дне по-прежнему запрещено
        treasury.pay_from_account(company_id=company.pk, actor_id=ceo.pk, money_account_id=acc.home_usd.pk,
                                  amount=D("1.00"), counterparty_id=SUPPLIER, payment_request_id=uuid.uuid4(),
                                  operation_type="PAY_HOME", entry_date=PREV_END, idempotency_key=key())


# ---------------------------------------------------------------- резервная копия

def test_backup_is_verified_by_manifest_not_by_word(tmp_path, settings, db):
    settings.BACKUP_DIR = str(tmp_path)
    name = make_backup(tmp_path, "fin-backup-ok")
    info = verify_backup(name)
    assert info["reference"] == name and info["files"] == ["db.pgc.age"] and len(info["manifest_sha256"]) == 64
    for bad in ("", "нет-такой", "../fin-backup-ok", "fin-backup-ok/..", "/etc"):
        with pytest.raises(BackupNotVerified):
            verify_backup(bad)
    stale = make_backup(tmp_path, "fin-backup-old", created=dt.datetime.now(dt.UTC) - dt.timedelta(hours=30))
    other = make_backup(tmp_path, "fin-backup-other-db", database="another_db")
    future = make_backup(tmp_path, "fin-backup-future", created=dt.datetime.now(dt.UTC) + dt.timedelta(hours=2))
    tampered = make_backup(tmp_path, "fin-backup-tampered")
    (tmp_path / tampered / "db.pgc.age").write_bytes(b"encrypted-dump-placeholdeR")  # тот же размер, другое содержимое
    missing = make_backup(tmp_path, "fin-backup-missing")
    (tmp_path / missing / "db.pgc.age").unlink()
    broken = make_backup(tmp_path, "fin-backup-broken")
    (tmp_path / broken / "manifest.json").write_text("{не json")
    for bad in (stale, other, future, tampered, missing, broken):
        with pytest.raises(BackupNotVerified):
            verify_backup(bad)
    settings.BACKUP_DIR = None
    with pytest.raises(BackupNotVerified):
        verify_backup(name)


def test_switch_refuses_unverified_backup(company, ceo, users, acc, backup_store):  # noqa: F811
    provisional(ceo, company, acc.office)
    for ref in ("backup-that-does-not-exist", "../backup-test-001"):
        with pytest.raises(BackupNotVerified):
            switch(ceo, company, history(acc.office), backup_reference=ref)
    make_backup(backup_store, "backup-old", created=dt.datetime.now(dt.UTC) - dt.timedelta(days=3))
    with pytest.raises(BackupNotVerified):
        switch(ceo, company, history(acc.office), backup_reference="backup-old")
    assert opening_source_state(company.pk)["mode"] == "PROVISIONAL"
    assert not JournalEntry.unscoped.filter(company=company, is_historical=True).exists()


# ---------------------------------------------------------------- API истории

def jline(line: Line) -> dict:
    return {k: str(v) for k, v in line.__dict__.items() if v is not None}


def jentries(entries):
    return [{**e, "entry_date": str(e["entry_date"]), "lines": [jline(ln) for ln in e["lines"]]} for e in entries]


def api_post(client, url, body, k=True):
    headers = {"Idempotency-Key": str(uuid.uuid4()) if k is True else k} if k else {}
    return client.post(f"/api/v1/{url}", body, format="json", headers=headers)


def test_history_switch_and_reconciliation_api(company, ceo, users, acc, api_client_for):  # noqa: F811
    provisional(ceo, company, acc.office)
    body = {"import_batch_id": str(uuid.uuid4()), "reason": "Утверждён исторический пакет",
            "backup_reference": "backup-test-001", "historical_entries": jentries(history(acc.office)),
            "expected_balances": [{"account": "1020", "amount": "1000.00"}, {"account": "2010", "amount": "-150.00"}]}
    recon = {"reason": "Сверка на 31.12.2026: в кассе на 5 больше",
             "items": [{"account": "1020", "side": "DEBIT", "amount": "5.00", "money_account_id": str(acc.office.pk)}]}
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        other = api_client_for(role)
        assert api_post(other, "history/switch-opening-source", body).status_code == 404
        assert api_post(other, "history/reconciliation/approve", recon).status_code == 404
    c = api_client_for("CEO")
    stale = api_post(api_client_for("CEO", fresh_mfa=False), "history/switch-opening-source", body)
    assert stale.status_code == 403 and stale.json()["error"]["code"] == "mfa_step_up_required"
    assert api_post(c, "history/switch-opening-source", body, k=False).status_code == 400
    early = api_post(c, "history/reconciliation/approve", recon)  # до замены расхождения входят в пакет замены
    assert early.status_code == 422 and early.json()["error"]["code"] == "opening_source_conflict"
    r = api_post(c, "history/switch-opening-source", {**body, "backup_reference": "no-such-backup"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "backup_not_verified"
    wrong = {**body, "expected_balances": [{"account": "1020", "amount": "999.00"}]}
    r = api_post(c, "history/switch-opening-source", wrong)
    assert r.status_code == 422 and r.json()["error"]["code"] == "opening_source_conflict"
    assert r.json()["error"]["details"]["differences"] == [
        {"account": "1020", "currency": "TJS", "expected": "999.00", "actual": "1000.00"}]
    assert opening_source_state(company.pk)["mode"] == "PROVISIONAL"  # при несовпадении ничего не изменилось
    assert not JournalEntry.unscoped.filter(company=company, is_historical=True).exists()

    k = str(uuid.uuid4())
    done = api_post(c, "history/switch-opening-source", body, k=k)
    assert done.status_code == 200, done.content
    assert done.json() == {"mode": "HISTORICAL", "provisional_entries": 0, "historical_entries": 3,
                           "invariant_ok": True}
    again = api_post(c, "history/switch-opening-source", body, k=k)
    assert again["Idempotent-Replay"] == "true" and again.json() == done.json()
    assert JournalEntry.unscoped.filter(company=company, is_historical=True, reversal_of__isnull=True).count() == 3
    assert bal(acc.office) == D("1000.00")

    k = str(uuid.uuid4())
    ok = api_post(c, "history/reconciliation/approve", recon, k=k)
    assert ok.status_code == 201 and len(ok.json()["entries"]) == 1
    assert api_post(c, "history/reconciliation/approve", recon, k=k)["Idempotent-Replay"] == "true"
    entry = JournalEntry.unscoped.get(company=company, operation_type="HISTORY_RECONCILIATION")
    assert (entry.entry_date, entry.is_historical, entry.approved_by_id) == (dt.date(2026, 12, 31), True, ceo.pk)
    sides = {ln.account_code: (ln.side, ln.amount_base) for ln in EntryLine.unscoped.filter(entry=entry)}
    assert sides == {"1020": ("DEBIT", D("5.00")), "3090": ("CREDIT", D("5.00"))}
    assert bal(acc.office) == D("1005.00")
    bad = api_post(c, "history/reconciliation/approve",
                   {"reason": "x", "items": [{"account": "3090", "side": "DEBIT", "amount": "1.00"}]})
    assert bad.status_code == 422
    assert "float" not in json.dumps(ok.json())


def test_history_summary_provisional_and_reconciliation_reading(company, ceo, users, acc, api_client_for):  # noqa: F811
    """Чтение сводки истории и временных остатков, ввод фактических остатков для сверки на 31.12.2026."""
    provisional(ceo, company, acc.office)
    actuals = {"items": [
        {"account": "1020", "amount": "1005.00", "money_account_id": str(acc.office.pk), "note": "пересчёт кассы"},
        {"account": "2010", "amount": "150.00", "counterparty_id": str(SUPPLIER)}]}
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):  # для остальных ролей раздела нет
        other = api_client_for(role)
        for url in ("history/summary", "history/provisional-balances", "history/reconciliation"):
            assert other.get(f"/api/v1/{url}").status_code == 404
        assert other.put("/api/v1/history/reconciliation", actuals, format="json").status_code == 404
    c = api_client_for("CEO")
    summary = c.get("/api/v1/history/summary").json()
    assert (summary["mode"], summary["provisional_entries"], summary["historical_entries"], summary["year_closed"],
            summary["invariant_ok"]) == ("PROVISIONAL", 2, 0, False, True)
    prov = c.get("/api/v1/history/provisional-balances").json()["results"]
    assert sorted((p["account"], p["side"], p["amount"]) for p in prov) == [
        ("1020", "DEBIT", "1000.00"), ("2010", "CREDIT", "150.00")]
    assert {p["counterparty_id"] for p in prov if p["account"] == "2010"} == {str(SUPPLIER)}
    stale = api_client_for("CEO", fresh_mfa=False).put("/api/v1/history/reconciliation", actuals, format="json")
    assert stale.status_code == 403
    bad = c.put("/api/v1/history/reconciliation", {"items": [{"account": "6010", "amount": "1.00"}]}, format="json")
    assert bad.status_code == 422  # сверяются только активы и обязательства
    before = JournalEntry.unscoped.filter(company=company).count()
    rec = c.put("/api/v1/history/reconciliation", actuals, format="json")
    assert rec.status_code == 200, rec.content
    items = {i["account"]: (i["calculated"], i["actual"], i["difference"]) for i in rec.json()["items"]}
    assert items == {"1020": ("1000.00", "1005.00", "5.00"), "2010": ("150.00", "150.00", "0.00")}
    assert (rec.json()["as_of"], rec.json()["open_differences"]) == ("2026-12-31", 1)
    assert JournalEntry.unscoped.filter(company=company).count() == before  # ввод факта учёт не меняет
    assert bal(acc.office) == D("1000.00")
    fixed = {"items": [{"account": "1020", "amount": "1000.00", "money_account_id": str(acc.office.pk)}]}
    again = c.put("/api/v1/history/reconciliation", fixed, format="json").json()  # повторный ввод заменяет значение
    assert (len(again["items"]), again["open_differences"]) == (2, 0)

    switch(ceo, company, history(acc.office))
    summary = c.get("/api/v1/history/summary").json()
    assert (summary["mode"], summary["confirmed_entries"], summary["unconfirmed_entries"],
            summary["import_batches"]) == ("HISTORICAL", 1, 2, 1)
    assert c.get("/api/v1/history/provisional-balances").json()["results"] == []
