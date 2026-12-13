"""Замена временных остатков исторической цепочкой (канон §9.3, решение директора №4; TEST_PLAN T-43, T-50, T-52…).

Сценарий: пилот на временных остатках → операции → утверждение исторического пакета. Инвариант «ровно один
источник остатков», сохранность операций, отсутствие двойного учёта, отказ без подтверждённой резервной копии.
Данные вымышленные; резервная копия — каталог с манифестом во временной папке.
"""

import datetime as dt
import hashlib
import json
import uuid
from decimal import Decimal as D

import pytest
from django.db import connection

from apps.ledger.models import EntryLine, JournalEntry

from .flow import Flow, book_is_balanced

pytestmark = pytest.mark.django_db
URL = "/history/switch-opening-source"
MONEY_CODES = ("1005", "1010", "1020", "1030", "1040", "1100", "1210", "2010", "2020")


def make_backup(root, name="backup-qa-001", *, age_hours=1, database=None, corrupt=False, with_dump=True):
    folder = root / name
    folder.mkdir()
    files = []
    for fname in (["db.pgc.age"] if with_dump else []) + ["files.tar.age"]:
        data = f"вымышленное содержимое {fname}".encode()
        (folder / fname).write_bytes(data + (b"!" if corrupt else b""))
        size = len(data) + (1 if corrupt else 0)
        files.append({"name": fname, "size": size, "sha256": hashlib.sha256(data).hexdigest()})
    created = dt.datetime.now(dt.UTC) - dt.timedelta(hours=age_hours)
    manifest = {"format": "fin-backup/1", "database": database or connection.settings_dict["NAME"],
                "created_at": created.strftime("%Y%m%dT%H%M%SZ"), "files": files}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return name


@pytest.fixture
def flow(company, users, api_client_for, settings, tmp_path):
    settings.BACKUP_DIR = str(tmp_path)
    return Flow(company, users, api_client_for)


def _line(account, side, amount, **kw):
    return {"account": account, "side": side, "amount": str(amount), **{k: str(v) for k, v in kw.items()}}


def provisional_money_lines(company):
    """Денежные строки действующих временных остатков: то, что обязана воспроизвести история."""
    return list(EntryLine.unscoped.filter(company_id=company.pk, entry__operation_type="OPENING_PROVISIONAL",
                                          entry__status="POSTED", side="DEBIT"))


def history_for(company, *, shift=None, split_office=True):
    """Историческая цепочка 2026, приводящая к тем же остаткам, что и временные.

    Для офисной кассы (TJS) — не один ввод, а «жизнь» года: остаток на 01.01.2026, поступление, расход.
    shift=(из_id, в_id, сумма) — намеренное искажение: часть остатка переносится на другой счёт."""
    entries = []
    for n, ln in enumerate(provisional_money_lines(company)):
        common = {"currency": ln.currency, "money_account_id": ln.money_account_id}
        if ln.currency != "TJS":
            common["fx_rate"] = ln.fx_rate
        amount, base = ln.amount, ln.amount_base
        if shift and ln.money_account_id == shift[0]:
            amount -= shift[2]
            base -= shift[2]
        if shift and ln.money_account_id == shift[1]:
            amount += shift[2]
            base += shift[2]
        if split_office and ln.account_code == "1020" and ln.currency == "TJS":
            start, income, spent = amount - D("4000.00"), D("5000.00"), D("1000.00")
            entries += [
                {"key": f"open-{n}", "operation_type": "OPENING_BALANCE", "entry_date": "2026-01-01", "lines": [
                    _line(ln.account_code, "DEBIT", start, **common), _line("3090", "CREDIT", start)]},
                {"key": f"in-{n}", "operation_type": "OTHER_INCOME", "entry_date": "2026-05-15",
                 "doc_confirmation": "CONFIRMED", "lines": [
                    _line(ln.account_code, "DEBIT", income, **common), _line("4020", "CREDIT", income)]},
                {"key": f"out-{n}", "operation_type": "EXPENSE_RECOGNIZE", "entry_date": "2026-07-20", "lines": [
                    _line("6010", "DEBIT", spent, expense_category_id=uuid.uuid4()),
                    _line(ln.account_code, "CREDIT", spent, **common)]},
            ]
            continue
        line = _line(ln.account_code, "DEBIT", amount, **common)
        if ln.currency != "TJS":
            line["amount_base"] = str(base)
        entries.append({"key": f"open-{n}", "operation_type": "OPENING_BALANCE", "entry_date": "2026-01-01",
                        "lines": [line, _line("3090", "CREDIT", base)]})
    return entries


def body(company, backup, **kw):
    out = {"import_batch_id": str(uuid.uuid4()), "reason": "QA: утверждён исторический пакет 2026",
           "backup_reference": backup, "historical_entries": history_for(company)}
    out.update(kw)
    return out


def state(flow):
    return flow.ok("CEO", "GET", "/history/opening-source")


def picture(flow, rid):
    """Всё, что замена источника не имеет права изменить."""
    accounts = {n: flow.account_balance(n) for n in ("onhand", "home", "home_usd", "office", "office_usd", "bank")}
    codes = {c: flow.bal(c) for c in MONEY_CODES}
    ops = sorted(JournalEntry.unscoped.filter(company_id=flow.company.pk, is_historical=False)
                 .exclude(operation_type__in=("OPENING_PROVISIONAL", "REVERSAL"))
                 .values_list("pk", "status", "operation_type"))
    return accounts, codes, ops, flow.totals(rid), flow.summary(), flow.reserved()


def operations(flow):
    """Операции пилота поверх временных остатков: заявка, оплата, документ, признание расхода; вторая — в резерве."""
    rid = flow.approved(who="ACCOUNTANT", amount="300.00")["id"]
    flow.pay(rid, "300.00")
    doc = flow.register_doc(rid, "300.00", who="ACCOUNTANT")["document"]
    flow.verify(rid, doc["id"])
    flow.approved(who="ACCOUNTANT", amount="150.00")
    return rid


def test_switch_keeps_operations_and_balances_and_leaves_exactly_one_source(flow, tmp_path):
    company = flow.company
    assert state(flow) == {**state(flow), "mode": "PROVISIONAL", "invariant_ok": True, "historical_entries": 0}
    provisional = state(flow)["provisional_entries"]
    assert provisional == len(provisional_money_lines(company)) > 0
    rid = operations(flow)
    before, capital_before = picture(flow, rid), flow.bal("3090") + flow.bal("4020") + flow.bal("6010")
    idem = str(uuid.uuid4())
    payload = body(company, make_backup(tmp_path))
    out = flow.call("CEO", "POST", URL, payload, expect=200, idem=idem).json()
    assert out["mode"] == "HISTORICAL" and out["provisional_entries"] == 0 and out["invariant_ok"] is True
    assert out["historical_entries"] == len(payload["historical_entries"])
    # операции пилота сохранены, остатки каждого счёта, показатели заявки, резервы и свободные средства — те же
    assert picture(flow, rid) == before
    expected_ops = {
        'EXPENSE_RECOGNIZE': 2,
        'OPENING_BALANCE': 6,
        'OPENING_PROVISIONAL': 6,
        'OTHER_INCOME': 1,
        'PAY_CASHIER': 1,
        'REVERSAL': 6,
        'SUP_OFFSET': 1,
    }
    assert book_is_balanced(company, expect=expected_ops)
    # двойного учёта нет: временные проводки сторнированы все до одной, капитал+результат не «удвоились»
    prov = JournalEntry.unscoped.filter(company_id=company.pk, operation_type="OPENING_PROVISIONAL")
    assert prov.count() == provisional and set(prov.values_list("status", flat=True)) == {"REVERSED"}
    assert flow.bal("3090") + flow.bal("4020") + flow.bal("6010") == capital_before
    hist = JournalEntry.unscoped.filter(company_id=company.pk, is_historical=True)
    assert all(e.entry_date.year == 2026 for e in hist)
    assert set(hist.values_list("doc_confirmation", flat=True)) == {"CONFIRMED", "UNCONFIRMED"}
    # повтор того же запроса — без новых проводок; новая замена невозможна; временный остаток больше не вводится
    total = JournalEntry.unscoped.filter(company_id=company.pk).count()
    again = flow.call("CEO", "POST", URL, payload, expect=200, idem=idem).json()
    assert again == out and JournalEntry.unscoped.filter(company_id=company.pk).count() == total
    other = body(company, "backup-qa-001", historical_entries=payload["historical_entries"])
    second = flow.call("CEO", "POST", URL, other, expect=(409, 422))
    assert second.json()["error"]["code"] == "opening_source_conflict"
    late = flow.call("CEO", "POST", f"/money-accounts/{flow.w['bank'].pk}/opening-balance",
                     {"amount": "5.00", "date": str(flow.w["today"])}, expect=(409, 422))
    assert late.json()["error"]["code"] == "opening_source_conflict"
    assert JournalEntry.unscoped.filter(company_id=company.pk).count() == total
    assert state(flow)["invariant_ok"] is True
    # работа после замены продолжается: новая оплата проходит
    rid2 = flow.approved(who="ACCOUNTANT", amount="50.00")["id"]
    flow.pay(rid2, "50.00")
    assert flow.account_balance("office") == before[0]["office"] - D("50.00")


@pytest.mark.parametrize("case", ["no_storage", "unknown", "stale", "corrupt", "other_db", "no_dump", "traversal",
                                  "blank"])
def test_switch_refused_without_verified_backup(flow, tmp_path, settings, case):
    company = flow.company
    rid = operations(flow)
    ref = {
        "no_storage": lambda: make_backup(tmp_path),
        "unknown": lambda: "backup-never-made",
        "stale": lambda: make_backup(tmp_path, age_hours=30),
        "corrupt": lambda: make_backup(tmp_path, corrupt=True),
        "other_db": lambda: make_backup(tmp_path, database="some_other_db"),
        "no_dump": lambda: make_backup(tmp_path, with_dump=False),
        "traversal": lambda: "../" + make_backup(tmp_path),
        "blank": lambda: " ",
    }[case]()
    if case == "no_storage":
        settings.BACKUP_DIR = ""
    before, count = picture(flow, rid), JournalEntry.unscoped.filter(company_id=company.pk).count()
    resp = flow.call("CEO", "POST", URL, body(company, ref), expect=(400, 422))
    if case != "blank":
        assert resp.json()["error"]["code"] == "backup_not_verified", resp.content
    assert state(flow)["mode"] == "PROVISIONAL" and state(flow)["invariant_ok"] is True
    assert JournalEntry.unscoped.filter(company_id=company.pk).count() == count
    assert picture(flow, rid) == before


def test_history_that_changes_total_balances_is_rolled_back_completely(flow, tmp_path):
    company = flow.company
    rid = operations(flow)
    before, count = picture(flow, rid), JournalEntry.unscoped.filter(company_id=company.pk).count()
    backup = make_backup(tmp_path)
    wrong = history_for(company)
    wrong.append({"key": "extra", "operation_type": "OTHER_INCOME", "entry_date": "2026-09-01", "lines": [
        _line("1020", "DEBIT", "0.01", money_account_id=flow.w["office"].pk), _line("4020", "CREDIT", "0.01")]})
    resp = flow.call("CEO", "POST", URL, body(company, backup, historical_entries=wrong), expect=(409, 422))
    assert resp.json()["error"]["code"] == "opening_source_conflict"
    # дубликат ключа строки пакета с другим содержимым — отказ целиком
    dup = history_for(company)
    dup.append({**dup[0], "entry_date": "2026-02-02"})
    flow.call("CEO", "POST", URL, body(company, backup, historical_entries=dup), expect=(400, 409, 422))
    # ожидаемые остатки сверки не совпали — отказ
    exp = [{"account": "1030", "currency": "TJS", "amount": "1.00"}]
    flow.call("CEO", "POST", URL, body(company, backup, expected_balances=exp), expect=(409, 422))
    # неуравновешенная историческая проводка
    bad = history_for(company)
    bad[0]["lines"][1]["amount"] = "1.00"
    flow.call("CEO", "POST", URL, body(company, backup, historical_entries=bad), expect=(400, 409, 422))
    assert JournalEntry.unscoped.filter(company_id=company.pk).count() == count
    assert not JournalEntry.unscoped.filter(company_id=company.pk, is_historical=True).exists()
    assert state(flow)["mode"] == "PROVISIONAL" and picture(flow, rid) == before


def test_history_cannot_move_money_between_accounts_of_same_kind(flow, tmp_path):
    """Контроль обязан быть по каждому денежному счёту, а не только по коду счёта главной книги:
    история, перекладывающая 700 TJS с одного банковского счёта на другой, меняет остатки обоих счетов."""
    company = flow.company
    second = flow.ok("CEO", "POST", "/money-accounts", {"kind": "BANK", "name": "Банк-2 QA", "currency": "TJS"})
    flow.ok("CEO", "POST", f"/money-accounts/{second['id']}/opening-balance",
            {"amount": "1000.00", "date": str(flow.w["today"])})
    rid = operations(flow)
    before = picture(flow, rid)
    bank2_before = D(flow.ok("CEO", "GET", f"/money-accounts/{second['id']}")["balance"])
    shifted = history_for(company, shift=(flow.w["bank"].pk, uuid.UUID(second["id"]), D("700.00")))
    resp = flow.call("CEO", "POST", URL, body(company, make_backup(tmp_path), historical_entries=shifted))
    after_bank2 = D(flow.ok("CEO", "GET", f"/money-accounts/{second['id']}")["balance"])
    assert resp.status_code in (409, 422), "замена принята, хотя остатки отдельных счетов изменились"
    assert (picture(flow, rid), after_bank2) == (before, bank2_before)


@pytest.mark.parametrize("role", ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"])
def test_opening_source_does_not_exist_for_non_ceo(flow, tmp_path, role):
    payload = body(flow.company, make_backup(tmp_path))
    flow.call(role, "POST", URL, payload, expect=404)
    flow.call(role, "GET", "/history/opening-source", expect=404)
    flow.call(role, "POST", "/history/reconciliation/approve", {"reason": "x", "items": []}, expect=404)
    assert state(flow)["mode"] == "PROVISIONAL"


def test_duplicate_rows_of_history_package_are_posted_once(flow, tmp_path):
    """Повтор строки пакета (тот же ключ, то же содержимое) не удваивает остаток."""
    company = flow.company
    rid = operations(flow)
    before = picture(flow, rid)
    entries = history_for(company)
    payload = body(company, make_backup(tmp_path), historical_entries=[*entries, dict(entries[0]), dict(entries[-1])])
    out = flow.call("CEO", "POST", URL, payload, expect=200).json()
    assert out["historical_entries"] == len(entries) and out["invariant_ok"] is True
    expected_ops = {
        'EXPENSE_RECOGNIZE': 2,
        'OPENING_BALANCE': 6,
        'OPENING_PROVISIONAL': 6,
        'OTHER_INCOME': 1,
        'PAY_CASHIER': 1,
        'REVERSAL': 6,
        'SUP_OFFSET': 1,
    }
    assert picture(flow, rid) == before and book_is_balanced(company, expect=expected_ops)
