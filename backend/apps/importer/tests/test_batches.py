"""A5-04: пакеты импорта истории 2026 в базе — только вымышленные данные.

Проверяется: хранение пакета (RLS, только CEO), дубликаты в файле и между пакетами, начальные остатки
расчётов, распределение на проект, подотчёт, атомарная замена временных остатков через
ledger.switch_opening_source, откат при несходимости, отсутствие двойного учёта, неизменность операций 2027.
"""
import base64
import datetime as dt
import uuid

import pytest

from apps.core.api_errors import DomainError
from apps.counterparties.models import Supplier
from apps.importer import batches
from apps.importer.models import ImportBatch, ImportKey
from apps.ledger import selectors as ledger_sel
from apps.ledger.models import JournalEntry
from apps.ledger.services import Line, business_today, opening_source_state, post_opening_provisional
from apps.projects.tests.test_projects import make_project
from apps.treasury import services as treasury
from apps.treasury.tests.conftest import acc, as_user, bal, fund, key  # noqa: F401
from conftest import client_for

D = __import__("decimal").Decimal
pytestmark = pytest.mark.django_db
HEADER = "Дата;Вид;Сумма;Валюта;Счёт;Документ;КонтрагентИД;Проект;Статья"
MAP = {"date": "Дата", "kind": "Вид", "amount": "Сумма", "currency": "Валюта", "money_account_id": "Счёт",
       "doc_number": "Документ", "counterparty_id": "КонтрагентИД", "project_id": "Проект", "budget_item": "Статья"}
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture(autouse=True)
def backup_store(tmp_path, settings):
    from apps.ledger.testing import make_backup

    settings.BACKUP_DIR = str(tmp_path)
    make_backup(tmp_path, "backup-test-001")


@pytest.fixture
def world(company, ceo, users, acc):  # noqa: F811
    with as_user(ceo):
        supplier = Supplier.objects.create(name="ООО «Вымышленный поставщик»")
    project = make_project(company)
    # Пилот: временные остатки — касса 1000, долг поставщику 150.
    fund(ceo, acc.office, "1000.00")
    with as_user(ceo):
        post_opening_provisional(company_id=company.pk, actor_id=ceo.pk, entry_date=dt.date(2026, 12, 10),
                                 idempotency_key=key(), scope_id=supplier.pk,
                                 lines=[Line("3090", "DEBIT", D("150.00")),
                                        Line("2010", "CREDIT", D("150.00"), counterparty_id=supplier.pk)])
    return {"acc": acc, "supplier": supplier, "project": project}


def csv(w, cash="1100,00", extra=()):
    office, s, p = w["acc"].office.pk, w["supplier"].pk, w["project"].pk
    lines = [HEADER, f"2026-01-01;OPENING;{cash};TJS;{office};OST-1;;;",
             f"2026-01-01;OPENING_PAYABLE;150,00;TJS;;OST-2;{s};;",
             f"2026-06-01;EXPENSE;100,00;TJS;{office};НКЛ-9;{s};{p};LABOR", *extra]
    return ("\n".join(lines) + "\n").encode()


def create(ceo, content, name="h.csv"):
    with as_user(ceo):
        return batches.create_batch(company_id=ceo.company_id, actor_id=ceo.pk, filename=name, content=content,
                                    mapping=MAP)


def confirm(ceo, batch, k=None, backup="backup-test-001"):
    with as_user(ceo):
        return batches.confirm_batch(company_id=ceo.company_id, actor_id=ceo.pk, batch_id=batch.pk,
                                     reason="Утверждён пакет истории (синтетика)", backup_reference=backup,
                                     idempotency_key=k or key())


def test_preview_carries_project_settlement_and_is_stored_confidential(world, ceo):
    b = create(ceo, csv(world))
    assert (b.status, b.is_confidential, b.errors_total, b.rows_total) == ("PREVIEWED", True, 0, 3)
    lines = [ln for e in b.preview["historical_entries"] for ln in e["lines"]]
    labor = [ln for ln in lines if ln["account"] == "5020"]
    assert labor == [{"account": "5020", "side": "DEBIT", "amount": "100.00", "currency": "TJS",
                      "project_id": str(world["project"].pk), "budget_item": "LABOR"}]
    payable = [ln for ln in lines if ln["account"] == "2010" and ln.get("counterparty_id")]
    assert payable[0]["counterparty_id"] == str(world["supplier"].pk)
    assert not JournalEntry.unscoped.filter(is_historical=True).exists()  # предпросмотр ничего не проводит


def test_unknown_objects_and_duplicates_are_errors(world, ceo):
    office = world["acc"].office.pk
    s = world["supplier"].pk
    bad = csv(world, extra=[f"2026-06-01;EXPENSE;100,00;TJS;{office};НКЛ-9;{s};{world['project'].pk};LABOR",
                            f"2026-07-01;EXPENSE;5,00;TJS;{office};Н-1;{s};{uuid.uuid4()};LABOR",
                            f"2026-07-02;SUPPLIER_PAYMENT;5,00;TJS;{office};;{uuid.uuid4()};;"])
    errs = {e[1] for e in create(ceo, bad).preview["errors"]}
    assert {"duplicate", "project_unknown", "counterparty_unknown"} <= errs


def test_confirm_switches_opening_source_atomically_and_keeps_2027(world, ceo, company):
    office = world["acc"].office
    with as_user(ceo):  # операция «2027 года» поверх временных остатков
        paid = treasury.pay_from_account(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=office.pk, amount=D("100.00"),
            counterparty_id=world["supplier"].pk, payment_request_id=uuid.uuid4(), operation_type="PAY_CASHIER",
            entry_date=business_today(), idempotency_key=key())
    snapshot = (paid.pk, paid.entry_date, paid.status, [(ln.account, ln.amount) for ln in paid.lines.all()])

    # История не сходится с временными остатками (касса 1200 → 1100 вместо 1000): откат целиком.
    wrong = create(ceo, csv(world, cash="1200,00"), name="wrong.csv")
    entries_before = JournalEntry.unscoped.filter(company=company).count()
    with pytest.raises(Exception) as exc:
        confirm(ceo, wrong)
    assert getattr(exc.value, "code", "") == "opening_source_conflict" or "Conflict" in type(exc.value).__name__
    wrong.refresh_from_db()
    assert wrong.status == "PREVIEWED" and not ImportKey.unscoped.exists()
    assert JournalEntry.unscoped.filter(company=company).count() == entries_before
    assert opening_source_state(company.pk)["mode"] == "PROVISIONAL" and bal(office) == D("900.00")

    good = create(ceo, csv(world), name="good.csv")
    k = key()
    confirmed = confirm(ceo, good, k=k)
    assert confirmed.status == "CONFIRMED" and confirmed.confirmed_by_id == ceo.pk
    assert confirm(ceo, good, k=k).status == "CONFIRMED"  # повтор — без второй замены
    state = opening_source_state(company.pk)
    assert (state["mode"], state["provisional_entries"], state["invariant_ok"]) == ("HISTORICAL", 0, True)
    assert JournalEntry.unscoped.filter(company=company, is_historical=True, reversal_of__isnull=True,
                                        import_batch_id=good.pk).count() == len(good.preview["historical_entries"])
    # Нет двойного учёта: касса и долг такие же, как до замены, оборотка сбалансирована.
    assert bal(office) == D("900.00")
    with as_user(ceo):
        assert ledger_sel.account_balance(company.pk, "2010", counterparty_id=world["supplier"].pk) \
            .amount_base == D("150.00")  # долг из истории = временному; оплата 2027 — аванс 1210 (§9.2)
        assert ledger_sel.account_balance(company.pk, "1210", counterparty_id=world["supplier"].pk) \
            .amount_base == D("100.00")
        assert ledger_sel.account_balance(company.pk, "5020").amount_base == D("100.00")
        tb = ledger_sel.trial_balance(company.pk)
    assert sum(r["debit"] for r in tb) == sum(r["credit"] for r in tb)
    paid.refresh_from_db()  # операция 2027 не изменена
    assert (paid.pk, paid.entry_date, paid.status, [(ln.account, ln.amount) for ln in paid.lines.all()]) == snapshot
    # Повторный импорт тех же строк — дубликаты; тот же файл — запрещён.
    again = create(ceo, csv(world).replace(b"OST-1", b"OST-1 "), name="again.csv")
    assert {e[1] for e in again.preview["errors"]} == {"duplicate"}
    with pytest.raises(DomainError) as dup:
        create(ceo, csv(world), name="same.csv")
    assert dup.value.code == "import_file_already_loaded"


def test_confirm_requires_backup_and_error_free_batch(world, ceo):
    b = create(ceo, csv(world))
    from apps.ledger.exceptions import LedgerError

    with pytest.raises(LedgerError):
        confirm(ceo, b, backup="нет-такой-копии")
    b.refresh_from_db()
    assert b.status == "PREVIEWED"
    office = world["acc"].office.pk
    broken = create(ceo, csv(world, extra=[f"2027-01-05;RECEIPT;1,00;TJS;{office};;;;"]), name="b.csv")
    with pytest.raises(DomainError) as exc:
        confirm(ceo, broken)
    assert exc.value.code == "import_batch_has_errors"  # частичный импорт запрещён; 2027 — не история


def test_attachment_pdf_only_and_cancel(world, ceo):
    b = create(ceo, csv(world))
    with as_user(ceo):
        f = batches.add_attachment(ceo, batch_id=b.pk, name="накладная.pdf", content=PDF)
        with pytest.raises(DomainError) as exc:
            batches.add_attachment(ceo, batch_id=b.pk, name="выписка.csv", content=b"a;b\n")
        assert exc.value.code == "attachment_type_not_allowed"
        assert batches.cancel_batch(batch_id=b.pk).status == "CANCELLED"
        with pytest.raises(DomainError):
            batches.add_attachment(ceo, batch_id=b.pk, name="ещё.pdf", content=PDF)
    b.refresh_from_db()
    assert b.attachments == [str(f.pk)] and f.is_confidential
    create(ceo, csv(world), name="h2.csv")  # отменённый пакет не блокирует повторную загрузку файла


def test_api_ceo_only_and_company_isolation(world, ceo, users):
    body = {"filename": "h.csv", "content_base64": base64.b64encode(csv(world)).decode(), "mapping": MAP}
    for role in ("ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"):
        c = client_for(users[role])
        assert c.post("/api/v1/import-batches", body, format="json", headers={"Idempotency-Key": key()}) \
            .status_code == 404
        assert c.get("/api/v1/import-batches").status_code == 404
    c = client_for(ceo)
    r = c.post("/api/v1/import-batches", body, format="json", headers={"Idempotency-Key": key()})
    assert r.status_code == 201, r.content
    pk = r.json()["id"]
    assert c.get(f"/api/v1/import-batches/{pk}").json()["preview"]["ok"] is True
    assert client_for(users["ACCOUNTANT"]).get(f"/api/v1/import-batches/{pk}").status_code == 404
    from conftest import make_company, make_user

    other_ceo = make_user(make_company(), "CEO")
    assert client_for(other_ceo).get(f"/api/v1/import-batches/{pk}").status_code == 404
    assert client_for(other_ceo).get("/api/v1/import-batches").json()["results"] == []
    assert ImportBatch.unscoped.count() == 1
