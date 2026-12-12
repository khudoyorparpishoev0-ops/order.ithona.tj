"""Формирование, раскрытие и экспорт отчётов. Права — policies (404 для закрытой роли), данные — selectors."""
import datetime as dt
import hashlib
import html
import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.timeutils import business_now, business_today

from . import policies, selectors

MAX_PERIOD_DAYS = 366 * 3
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
NOTE_TEXT = {
    "BASE_CURRENCY": "Суммы — в TJS-эквиваленте по курсу операции.",
    "OPERATION_CURRENCY": "Суммы — в валюте операции.",
    "SNAPSHOT_NOW": "Срез на текущий момент; период не применяется.",
    "YEAR_CLOSE": "Проводки закрытия года, попавшие в период, входят в обороты счетов доходов и расходов.",
}


def not_found():
    return DomainError("not_found", "Не найдено", status=404)


def _date(raw, name):
    try:
        return dt.date.fromisoformat(str(raw))
    except ValueError as exc:
        raise DomainError("validation_error", f"Неверная дата: {name}", status=400) from exc


def parse_params(raw) -> dict:
    """Период — календарные дни Asia/Dushanbe (дата проводки уже «порезана» по Душанбе).
    По умолчанию — текущий месяц."""
    today = business_today()
    date_from = _date(raw["date_from"], "date_from") if raw.get("date_from") else today.replace(day=1)
    date_to = _date(raw["date_to"], "date_to") if raw.get("date_to") else today
    if date_from > date_to or (date_to - date_from).days > MAX_PERIOD_DAYS:
        raise DomainError("validation_error", "Неверный период", status=400)
    currency = (raw.get("currency") or "").strip().upper() or None
    if currency is not None and not (len(currency) == 3 and currency.isalpha()):
        raise DomainError("validation_error", "Неверная валюта", status=400)
    return {"date_from": date_from, "date_to": date_to, "currency": currency}


def _report_or_404(code):
    report = policies.allowed(code)
    if report is None:
        raise not_found()
    return report


def build(code, raw_params) -> dict:
    report = _report_or_404(code)
    params = parse_params(raw_params)
    data = selectors.BUILDERS[code](params)
    data["generated_at"] = business_now()
    if report.confidential:
        audit.record("reports.viewed", object_type="report", object_id=code,
                     data={"params": _plain(data["params"]), "rows": len(data["rows"])})
    return data


def drilldown(code, raw_params, line_key) -> dict:
    _report_or_404(code)
    drill = selectors.DRILLS.get(code)
    operations = drill(parse_params(raw_params), str(line_key or "")) if drill else None
    if operations is None:  # чужая или несуществующая строка неотличима от отсутствующей
        raise not_found()
    return {"code": code, "line": line_key, "operations": operations}


def _plain(value):
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dt.date | dt.datetime):
        return value.isoformat()
    return value


def _text(value) -> str:
    """Защита от формульных инъекций: текст, начинающийся с = + - @, экранируется (REPORTS_SPEC §1, п. 9)."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_PREFIXES) else text


def render_xlsx(data, *, company_name, user_name) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Отчёт"
    bold = Font(bold=True)
    period = data["params"]
    head = [
        ("Компания", company_name), ("Отчёт", data["title"]),
        ("Период", f"{period['date_from']} — {period['date_to']}" if "date_from" in period else "на текущий момент"),
        ("Сформирован (Душанбе)", data["generated_at"].strftime("%d.%m.%Y %H:%M")), ("Сформировал", user_name),
        ("Гриф", "Конфиденциально" if data["confidential"] else "Для служебного пользования"),
        ("Сверка с главной книгой", "сверено" if data["control"]["reconciled"] else "НЕ СВЕРЕНО"),
    ]
    for label, value in head:
        ws.append([_text(label), _text(value)])
        ws.cell(row=ws.max_row, column=1).font = bold
    ws.append([])
    ws.append(["Показатель"] + [_text(c["title"]) for c in data["columns"]])
    for cell in ws[ws.max_row]:
        cell.font = bold
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row in data["rows"]:
        ws.append([_text(row["label"])])
        r = ws.max_row
        if row["kind"] in ("SECTION", "TOTAL"):
            ws.cell(row=r, column=1).font = bold
        for idx, col in enumerate(data["columns"], start=2):
            value = row["cells"].get(col["key"])
            if value is None:
                continue
            cell = ws.cell(row=r, column=idx)
            if col["type"] == "money" and isinstance(value, Decimal):
                cell.value = value  # числовая ячейка из Decimal, два знака
                cell.number_format = "#,##0.00"
            else:
                cell.value = _text(value)
            if row["kind"] == "TOTAL":
                cell.font = bold
    ws.column_dimensions["A"].width = 60
    for idx in range(len(data["columns"])):
        ws.column_dimensions[chr(ord("B") + idx)].width = 24
    info = wb.create_sheet("Параметры")
    info.append(["Код отчёта", data["code"]])
    for key, value in data["params"].items():
        info.append([_text(key), _text(value)])
    for note in data["notes"]:
        info.append(["Примечание", _text(NOTE_TEXT.get(note, note))])
    for check in data["control"]["checks"]:
        info.append([_text(check["name"]), check["report"], check["ledger"], "да" if check["ok"] else "НЕТ"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _no_fetch(url, *args, **kwargs):
    """PDF строится только из переданной строки: внешние и локальные ресурсы не загружаются."""
    raise ValueError("resource loading is disabled")


def _money(value: Decimal) -> str:
    return f"{value:,.2f}".replace(",", "\u00a0")


_PDF_CSS = """
@page { size: A4 landscape; margin: 14mm;
  @bottom-right { content: counter(page) " / " counter(pages); font-size: 8pt } }
body { font-family: "DejaVu Sans", sans-serif; font-size: 9pt; color: #111 }
h1 { font-size: 13pt; margin: 0 0 6pt }
table { border-collapse: collapse; width: 100% }
table.head { width: auto; margin-bottom: 8pt }
table.head td { padding: 1pt 8pt 1pt 0; border: 0 }
th, td { border-bottom: 0.4pt solid #999; padding: 3pt 4pt; text-align: left; vertical-align: top }
td.num, th.num { text-align: right; white-space: nowrap }
tr.SECTION td, tr.TOTAL td { font-weight: bold }
p.note { font-size: 8pt; margin: 4pt 0 0 }
"""


def render_html(data, *, company_name, user_name) -> str:
    """HTML печатной формы из того же словаря, что экран и Excel. Весь текст экранируется."""
    e = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    period = data["params"]
    head = [
        ("Компания", company_name),
        ("Период", f"{period['date_from']} — {period['date_to']}" if "date_from" in period else "на текущий момент"),
        ("Сформирован (Душанбе)", data["generated_at"].strftime("%d.%m.%Y %H:%M")), ("Сформировал", user_name),
        ("Гриф", "Конфиденциально" if data["confidential"] else "Для служебного пользования"),
        ("Сверка с главной книгой", "сверено" if data["control"]["reconciled"] else "НЕ СВЕРЕНО"),
    ]
    out = ["<!DOCTYPE html><html lang=\"ru\"><head><meta charset=\"utf-8\">",
           f"<title>{e(data['title'])}</title><style>{_PDF_CSS}</style></head><body>",
           f"<h1>{e(data['title'])}</h1><table class=\"head\">"]
    out += [f"<tr><td>{e(label)}</td><td>{e(value)}</td></tr>" for label, value in head]
    out.append("</table><table><thead><tr><th>Показатель</th>")
    for col in data["columns"]:
        cls = " class=\"num\"" if col["type"] == "money" else ""
        out.append(f"<th{cls}>{e(col['title'])}</th>")
    out.append("</tr></thead><tbody>")
    for row in data["rows"]:
        kind = row["kind"] if row["kind"] in ("LINE", "SECTION", "TOTAL") else "LINE"
        out.append(f"<tr class=\"{kind}\"><td>{e(row['label'])}</td>")
        for col in data["columns"]:
            value = row["cells"].get(col["key"])
            if value is None:
                out.append("<td></td>")
            elif col["type"] == "money" and isinstance(value, Decimal):
                out.append(f"<td class=\"num\">{e(_money(value))}</td>")
            else:
                out.append(f"<td>{e(value)}</td>")
        out.append("</tr>")
    out.append("</tbody></table>")
    for key, value in data["params"].items():
        out.append(f"<p class=\"note\">{e(key)}: {e(value)}</p>")
    out += [f"<p class=\"note\">{e(NOTE_TEXT.get(note, note))}</p>" for note in data["notes"]]
    out.append("</body></html>")
    return "".join(out)


def render_pdf(data, *, company_name, user_name) -> bytes:
    from weasyprint import HTML  # тяжёлый импорт — только при экспорте

    return HTML(string=render_html(data, company_name=company_name, user_name=user_name),
                url_fetcher=_no_fetch).write_pdf()


RENDERERS = {"XLSX": (render_xlsx, "xlsx"), "PDF": (render_pdf, "pdf")}


def export(code, raw_params, fmt, *, company_name, user_name) -> tuple[bytes, str, str]:
    """Экспорт строится из того же словаря, что и экран: больше экрана он вернуть не может.
    Возвращает (содержимое, имя файла, формат)."""
    report = _report_or_404(code)
    fmt = str(fmt).upper()
    if fmt not in policies.EXPORT_FORMATS or fmt not in RENDERERS:
        raise DomainError("format_not_supported", "Формат экспорта не поддерживается", status=400)
    params = parse_params(raw_params)
    data = selectors.BUILDERS[code](params)
    data["generated_at"] = business_now()
    if not data["control"]["reconciled"]:
        raise DomainError("report_not_reconciled", "Отчёт не сверен с главной книгой и не экспортируется",
                          status=409)
    render, ext = RENDERERS[fmt]
    content = render(data, company_name=company_name, user_name=user_name)
    audit.record("reports.exported", object_type="report", object_id=code,
                 data={"format": fmt, "params": _plain(data["params"]), "rows": len(data["rows"]),
                       "sha256": hashlib.sha256(content).hexdigest(), "confidential": report.confidential})
    return content, f"{code}_{params['date_from']}_{params['date_to']}.{ext}", fmt
