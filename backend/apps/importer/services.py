"""Мастер импорта истории 2026 — техническая подготовка (A5-04, AGENT-05).

Только чистые функции: разбор файла → сопоставление колонок → проверка → дубликаты → предварительный просмотр.
Модуль НИЧЕГО не пишет в базу и не проводит: результат просмотра — пакет `historical_entries` в формате
`ledger_opening_source` (замена временных остатков), который применяет только CEO отдельной командой
с резервной копией, сверкой и атомарным откатом (модуль ledger, A2-10). Реальные данные компании не загружаются.

Правила (канон §9.3, решение №4):
- дата операции — только 2026 год; 2027 и позже отвергаются (история не трогает операции 2027);
- строка «начальный остаток» допустима только на 01.01.2026 (точка входа), повторный ввод остатков
  на 01.01.2027 запрещён — это и есть защита от двойного учёта остатков;
- деньги — Decimal, без float; курс обязателен для валюты ≠ TJS;
- строка без документа помечается UNCONFIRMED и аудит не проходит;
- дубликат — одинаковые (дата, счёт, сумма, валюта, контрагент, номер документа) внутри файла или
  с ключами уже загруженных пакетов.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
YEAR = 2026
OPENING_DATE = dt.date(YEAR, 1, 1)

# Канонические поля строки импорта и обязательность.
FIELDS = {
    "date": True, "kind": True, "amount": True, "currency": True, "money_account_id": True,
    "counter_account": False, "fx_rate": False, "counterparty": False, "doc_number": False,
    "description": False,
}
# Вид строки → (operation_type, счёт корреспонденции по умолчанию, деньги приходят?)
KINDS = {
    "OPENING": ("OPENING_BALANCE", "3090", True),
    "RECEIPT": ("OTHER_INCOME", "4020", True),
    "CUSTOMER_RECEIPT": ("CUST_PAYMENT", "1200", True),
    # Оплата расхода (канон §9.2): деньги → 1210; при документе — признание Дт 6010 / Кт 2010 и зачёт
    # Дт 2010 / Кт 1210; без документа расход не признаётся (сальдо 1210, UNCONFIRMED).
    "EXPENSE": (None, "1210", False),
    "SUPPLIER_PAYMENT": (None, "1210", False),
}
PAY_OP = {"1020": "PAY_CASHIER", "1100": "PAY_ACCOUNTABLE", "1030": "PAY_BANK", "1010": "PAY_HOME",
          "1005": "PAY_CEO"}
MONEY_ACCOUNTS = {"1005", "1010", "1020", "1030", "1100"}


class ImportError_(Exception):
    pass


@dataclass
class Row:
    n: int
    data: dict
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.errors


def parse(content: bytes, filename: str) -> tuple[list[str], list[list[str]]]:
    """CSV (UTF-8, разделитель , или ;) или XLSX (первый лист). Возвращает заголовок и строки-строки."""
    name = filename.lower()
    if name.endswith(".csv"):
        text = content.decode("utf-8-sig")
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;")
        rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    elif name.endswith(".xlsx"):
        from openpyxl import load_workbook

        ws = load_workbook(io.BytesIO(content), read_only=True, data_only=True).worksheets[0]
        rows = [["" if c is None else (c.isoformat()[:10] if isinstance(c, (dt.date, dt.datetime)) else str(c))
                 for c in r] for r in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(c.strip() for c in r)]
    else:
        raise ImportError_("unsupported_format")
    if not rows:
        raise ImportError_("empty_file")
    return [h.strip() for h in rows[0]], rows[1:]


def map_columns(header: list[str], mapping: dict[str, str]) -> dict[str, int]:
    """mapping: каноническое поле → имя колонки файла. Неизвестные поля и отсутствующие колонки — ошибка."""
    unknown = set(mapping) - set(FIELDS)
    if unknown:
        raise ImportError_(f"unknown_fields:{','.join(sorted(unknown))}")
    missing = [f for f, req in FIELDS.items() if req and f not in mapping]
    if missing:
        raise ImportError_(f"required_fields_not_mapped:{','.join(missing)}")
    idx = {}
    for f, col in mapping.items():
        if col not in header:
            raise ImportError_(f"column_not_found:{col}")
        idx[f] = header.index(col)
    return idx


def _money(s: str, n: int) -> Decimal:
    s = (s or "").replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        v = Decimal(s)
    except InvalidOperation as e:
        raise ValueError("amount_invalid") from e
    if v != v.quantize(CENT):
        raise ValueError("amount_more_than_2_decimals")
    if v <= 0:
        raise ValueError("amount_not_positive")
    return v


def validate(raw_rows: list[list[str]], idx: dict[str, int], *, known_accounts: dict[str, dict]) -> list[Row]:
    """known_accounts: money_account_id → {"code": "1020", "currency": "TJS"} (из казначейства, только CEO)."""
    out = []
    for n, r in enumerate(raw_rows, start=2):
        d = {f: (r[i].strip() if i < len(r) else "") for f, i in idx.items()}
        row = Row(n, d)
        try:
            day = dt.date.fromisoformat(d["date"])
            if day.year != YEAR:
                row.errors.append("date_outside_2026")  # 2027 и позже — не история; операции 2027 не трогаем
            d["date"] = day
        except ValueError:
            row.errors.append("date_invalid")
        if d["kind"] not in KINDS:
            row.errors.append("kind_unknown")
        elif d["kind"] == "OPENING" and isinstance(d["date"], dt.date) and d["date"] != OPENING_DATE:
            row.errors.append("opening_only_on_2026_01_01")  # остатки 01.01.2027 не вводятся отдельно (§9.3)
        try:
            d["amount"] = _money(d["amount"], n)
        except ValueError as e:
            row.errors.append(str(e))
        acc = known_accounts.get(d["money_account_id"])
        if acc is None:
            row.errors.append("money_account_unknown")
        elif acc["currency"] != d["currency"]:
            row.errors.append("currency_mismatch_account")
        if d["currency"] != "TJS":
            try:
                rate = Decimal(d.get("fx_rate") or "")
                if rate <= 0:
                    raise InvalidOperation
                d["fx_rate"] = rate
            except InvalidOperation:
                row.errors.append("fx_rate_required")
        if not d.get("doc_number"):
            row.warnings.append("no_document_unconfirmed")
        out.append(row)
    return out


def dedup_key(d: dict) -> str:
    parts = [str(d.get(k, "")) for k in ("date", "money_account_id", "amount", "currency", "counterparty",
                                          "doc_number", "kind")]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def mark_duplicates(rows: list[Row], existing_keys: set[str] = frozenset()) -> int:
    seen, dup = set(existing_keys), 0
    for row in rows:
        if not row.ok:
            continue
        k = dedup_key(row.data)
        if k in seen:
            row.errors.append("duplicate")
            dup += 1
        seen.add(k)
        row.data["dedup_key"] = k
    return dup


def preview(rows: list[Row], *, known_accounts: dict[str, dict]) -> dict:
    """Пакет historical_entries и итоги по денежным счетам. Пакет строится, только если ошибок нет:
    частичный импорт запрещён (атомарность на уровне пакета)."""
    errors = [(r.n, e) for r in rows for e in r.errors]
    entries, by_account = [], {}
    for r in rows:
        if not r.ok:
            continue
        d = r.data
        op, counter, inflow = KINDS[d["kind"]]
        if d["kind"] not in ("EXPENSE", "SUPPLIER_PAYMENT"):
            counter = d.get("counter_account") or counter
        if counter in MONEY_ACCOUNTS:
            errors.append((r.n, "counter_account_is_money"))  # перемещения — отдельной операцией передачи
            continue
        acc = known_accounts[d["money_account_id"]]
        rate = d["fx_rate"] if d["currency"] != "TJS" else Decimal("1")
        base = (d["amount"] * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        money = {"account": acc["code"], "side": "DEBIT" if inflow else "CREDIT", "amount": str(d["amount"]),
                 "currency": d["currency"], "money_account_id": d["money_account_id"]}
        if d["currency"] != "TJS":
            money["fx_rate"] = str(rate)
        other = {"account": counter, "side": "CREDIT" if inflow else "DEBIT", "amount": str(base),
                 "currency": "TJS"}
        if op is None:
            op = PAY_OP[acc["code"]]
        confirmed = "CONFIRMED" if d.get("doc_number") else "UNCONFIRMED"
        entries.append({"key": d["dedup_key"], "operation_type": op, "entry_date": d["date"].isoformat(),
                        "doc_confirmation": confirmed, "lines": [money, other] if inflow else [other, money]})
        if d["kind"] == "EXPENSE" and d.get("doc_number"):
            exp = d.get("counter_account") if d.get("counter_account") not in (None, "", "1210") else "6010"
            entries.append({"key": d["dedup_key"] + ":rec", "operation_type": "EXPENSE_RECOGNIZE",
                            "entry_date": d["date"].isoformat(), "doc_confirmation": "CONFIRMED", "lines": [
                                {"account": exp, "side": "DEBIT", "amount": str(base), "currency": "TJS"},
                                {"account": "2010", "side": "CREDIT", "amount": str(base), "currency": "TJS"}]})
            entries.append({"key": d["dedup_key"] + ":off", "operation_type": "SUP_OFFSET",
                            "entry_date": d["date"].isoformat(), "doc_confirmation": "CONFIRMED", "lines": [
                                {"account": "2010", "side": "DEBIT", "amount": str(base), "currency": "TJS"},
                                {"account": "1210", "side": "CREDIT", "amount": str(base), "currency": "TJS"}]})
        sign = d["amount"] if inflow else -d["amount"]
        by_account[d["money_account_id"]] = by_account.get(d["money_account_id"], Decimal("0")) + sign
    ok = not errors
    return {"ok": ok, "errors": errors, "historical_entries": entries if ok else [],
            "closing_by_account": {k: str(v) for k, v in by_account.items()},
            "unconfirmed": sum(1 for e in entries if e["doc_confirmation"] == "UNCONFIRMED"),
            "rows": len(rows)}


def reconcile(closing_by_account: dict[str, str], actual_31_12: dict[str, str]) -> dict:
    """Сверка расчётных остатков на 31.12.2026 с фактическими — по КАЖДОМУ денежному счёту (см. D-21)."""
    diff = {}
    for acc in set(closing_by_account) | set(actual_31_12):
        a = Decimal(closing_by_account.get(acc, "0"))
        b = Decimal(actual_31_12.get(acc, "0"))
        if a != b:
            diff[acc] = str(b - a)
    return {"ok": not diff, "differences": diff}
