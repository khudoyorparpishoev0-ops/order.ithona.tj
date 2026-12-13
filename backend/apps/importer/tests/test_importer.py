"""A5-04: каркас мастера импорта истории 2026 — только вымышленные данные, без записи в базу."""
import io
from decimal import Decimal as D

import pytest

from apps.importer import services as imp

# Фиксированные вымышленные id: параметры теста не должны меняться между процессами pytest-xdist.
OFFICE, BANK_USD = "00000000-0000-7000-8000-000000000001", "00000000-0000-7000-8000-000000000002"
ACCOUNTS = {OFFICE: {"code": "1020", "currency": "TJS"}, BANK_USD: {"code": "1030", "currency": "USD"}}
HEADER = "Дата;Вид;Сумма;Валюта;Счёт;Курс;Документ;Контрагент;Источник;КонтрагентИД"
MAP = {"date": "Дата", "kind": "Вид", "amount": "Сумма", "currency": "Валюта", "money_account_id": "Счёт",
       "fx_rate": "Курс", "doc_number": "Документ", "counterparty": "Контрагент",
       "fx_rate_source": "Источник", "counterparty_id": "КонтрагентИД"}


def _csv(*lines):
    return ("\n".join([HEADER, *lines]) + "\n").encode()


def _run(content, name="h.csv", existing=frozenset()):
    header, raw = imp.parse(content, name)
    rows = imp.validate(raw, imp.map_columns(header, MAP), known_accounts=ACCOUNTS)
    imp.mark_duplicates(rows, existing)
    return rows, imp.preview(rows, known_accounts=ACCOUNTS)


def _balanced(entry):
    dr = sum(D(ln["amount"]) for ln in entry["lines"] if ln["side"] == "DEBIT" and ln["currency"] == "TJS")
    cr = sum(D(ln["amount"]) for ln in entry["lines"] if ln["side"] == "CREDIT" and ln["currency"] == "TJS")
    usd = [ln for ln in entry["lines"] if ln["currency"] != "TJS"]
    for ln in usd:
        v = (D(ln["amount"]) * D(ln["fx_rate"])).quantize(D("0.01"))
        dr, cr = (dr + v, cr) if ln["side"] == "DEBIT" else (dr, cr + v)
    return dr == cr


def test_full_year_preview_is_balanced_and_reconciles_per_account():
    rows, p = _run(_csv(
        f"2026-01-01;OPENING;10000,00;TJS;{OFFICE};;OST-1;;;",
        f"2026-01-01;OPENING;500.00;USD;{BANK_USD};10.95;OST-2;;NBT;",
        f"2026-03-10;CUSTOMER_RECEIPT;2 500,00;TJS;{OFFICE};;ПКО-7;Заказчик-А;;00000000-0000-7000-8000-0000000000c1",
        f"2026-04-02;EXPENSE;1200.00;TJS;{OFFICE};;НКЛ-15;Поставщик-Б;;00000000-0000-7000-8000-0000000000c3",
        f"2026-05-02;SUPPLIER_PAYMENT;300.00;TJS;{OFFICE};;;Поставщик-В;;00000000-0000-7000-8000-0000000000c2"))
    assert p["ok"], p["errors"]
    assert all(_balanced(e) for e in p["historical_entries"])
    ops = [e["operation_type"] for e in p["historical_entries"]]
    assert ops.count("EXPENSE_RECOGNIZE") == 1 and ops.count("SUP_OFFSET") == 1  # только расход с документом
    assert p["unconfirmed"] == 1  # оплата без документа — «неподтверждённая», не аудит
    assert p["closing_by_account"][OFFICE] == "11000.00"
    assert imp.reconcile(p["closing_by_account"], {OFFICE: "11000.00", BANK_USD: "500.00"})["ok"]
    bad = imp.reconcile(p["closing_by_account"], {OFFICE: "10300.00", BANK_USD: "1200.00"})
    assert bad["differences"] == {OFFICE: "-700.00", BANK_USD: "700.00"}  # перенос между счетами виден (D-21)


@pytest.mark.parametrize("line,code", [
    (f"2027-01-03;RECEIPT;100.00;TJS;{OFFICE};;Д-1;", "date_outside_2026"),
    (f"2026-12-31;OPENING;100.00;TJS;{OFFICE};;Д-1;", "opening_only_on_2026_01_01"),
    (f"2026-02-01;RECEIPT;100.005;TJS;{OFFICE};;Д-1;", "amount_more_than_2_decimals"),
    (f"2026-02-01;RECEIPT;-5;TJS;{OFFICE};;Д-1;", "amount_not_positive"),
    (f"2026-02-01;RECEIPT;abc;TJS;{OFFICE};;Д-1;", "amount_invalid"),
    (f"2026-02-01;RECEIPT;10.00;USD;{BANK_USD};;Д-1;", "fx_rate_required"),
    (f"2026-02-01;RECEIPT;10.00;TJS;{BANK_USD};;Д-1;", "currency_mismatch_account"),
    ("2026-02-01;RECEIPT;10.00;TJS;00000000-0000-7000-8000-0000000000ff;;Д-1;", "money_account_unknown"),
    (f"2026-02-31;RECEIPT;10.00;TJS;{OFFICE};;Д-1;", "date_invalid"),
    (f"2026-02-01;LOAN;10.00;TJS;{OFFICE};;Д-1;", "kind_unknown"),
])
def test_invalid_row_blocks_whole_package(line, code):
    rows, p = _run(_csv(f"2026-01-01;OPENING;10.00;TJS;{OFFICE};;OST;", line))
    assert not p["ok"] and p["historical_entries"] == []  # частичного импорта нет
    assert any(c == code for _, c in p["errors"]), p["errors"]


def test_duplicates_inside_file_and_against_previous_package():
    line = f"2026-03-10;RECEIPT;250.00;TJS;{OFFICE};;ПКО-1;Заказчик"
    rows, p = _run(_csv(line, line))
    assert not p["ok"] and [c for _, c in p["errors"]] == ["duplicate"]
    rows1, p1 = _run(_csv(line))
    keys = {e["key"] for e in p1["historical_entries"]}
    _, p2 = _run(_csv(line), existing=keys)  # повторная загрузка того же файла (сценарий 22)
    assert not p2["ok"] and p2["historical_entries"] == []


def test_mapping_errors():
    header, _ = imp.parse(_csv(), "h.csv")
    with pytest.raises(imp.ImportError_, match="required_fields_not_mapped"):
        imp.map_columns(header, {"date": "Дата"})
    with pytest.raises(imp.ImportError_, match="column_not_found"):
        imp.map_columns(header, {**MAP, "amount": "Итого"})
    with pytest.raises(imp.ImportError_, match="unknown_fields"):
        imp.map_columns(header, {**MAP, "profit": "Дата"})
    with pytest.raises(imp.ImportError_, match="unsupported_format"):
        imp.parse(b"x", "h.pdf")


def test_xlsx_same_result_as_csv():
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    for line in [HEADER, f"2026-01-01;OPENING;10000.00;TJS;{OFFICE};;OST-1;;;",
                 f"2026-03-10;RECEIPT;250.00;TJS;{OFFICE};;ПКО-1;Заказчик"]:
        ws.append(line.split(";"))
    buf = io.BytesIO()
    wb.save(buf)
    _, px = _run(buf.getvalue(), "h.xlsx")
    _, pc = _run(_csv(f"2026-01-01;OPENING;10000.00;TJS;{OFFICE};;OST-1;;;",
                      f"2026-03-10;RECEIPT;250.00;TJS;{OFFICE};;ПКО-1;Заказчик"))
    assert px == pc and px["ok"]


def test_counter_account_cannot_be_money_no_double_count():
    rows, p = _run(_csv(f"2026-03-10;RECEIPT;250.00;TJS;{OFFICE};;ПКО-1;"),)
    header, raw = imp.parse(("Дата;Вид;Сумма;Валюта;Счёт;Корр\n"
                             f"2026-03-10;RECEIPT;250.00;TJS;{OFFICE};1030\n").encode(), "h.csv")
    m = {"date": "Дата", "kind": "Вид", "amount": "Сумма", "currency": "Валюта", "money_account_id": "Счёт",
         "counter_account": "Корр"}
    rows = imp.validate(raw, imp.map_columns(header, m), known_accounts=ACCOUNTS)
    imp.mark_duplicates(rows)
    p = imp.preview(rows, known_accounts=ACCOUNTS)
    assert not p["ok"] and ("counter_account_is_money" in [c for _, c in p["errors"]])


def test_no_float_anywhere():
    import inspect

    assert "float(" not in inspect.getsource(imp)
