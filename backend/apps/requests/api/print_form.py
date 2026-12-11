"""Печатная форма заявки: простой HTML без внешних ресурсов. Строится из того же словаря, что и карточка в API,
поэтому роль видит на бумаге ровно то, что видит на экране. Все значения экранируются."""
from django.utils.html import escape

LABELS = [
    ("number", "Номер"), ("created_at", "Дата"), ("purpose", "Назначение"), ("currency", "Валюта"),
    ("requested_amount", "Запрошено"), ("approved_amount", "Утверждено"), ("due_date", "Срок оплаты"),
    ("priority", "Приоритет"), ("approval_status", "Согласование"), ("payment_status", "Оплата"),
    ("document_status", "Документы"), ("comment", "Комментарий"),
]
TOTALS = {
    "approved": "Утверждено", "paid": "Оплачено", "remaining_to_pay": "Осталось оплатить",
    "expense_recognized": "Расход признан", "documents_pending_verification": "Документы на проверке",
    "paid_without_verified_documents": "Оплачено без проверенных документов",
    "recognized_unpaid": "Признано, не оплачено", "refunded": "Возвращено", "over_limit": "Сверх утверждённого",
}
STYLE = ("body{font:12pt/1.4 serif;margin:2cm;color:#000}table{border-collapse:collapse;width:100%;margin:8pt 0}"
         "td,th{border:1px solid #000;padding:3pt 6pt;text-align:left}h1{font-size:16pt}.num{text-align:right}")


def _cell(value) -> str:
    return "" if value is None else escape(str(value))


def render(data: dict) -> str:
    rows = "".join(f"<tr><th>{escape(label)}</th><td>{_cell(data.get(key))}</td></tr>" for key, label in LABELS)
    items = "".join(
        f"<tr><td>{n}</td><td>{_cell(i['name'])}</td><td>{_cell(i['manufacturer'])}</td><td>{_cell(i['model'])}</td>"
        f"<td class=num>{_cell(i['quantity'])}</td><td>{_cell(i['unit'])}</td><td class=num>{_cell(i['price'])}</td>"
        f"<td class=num>{_cell(i['total'])}</td></tr>"
        for n, i in enumerate(data.get("items", []), start=1))
    totals = "".join(f"<tr><th>{escape(TOTALS[k])}</th><td class=num>{_cell(v)}</td></tr>"
                     for k, v in data.get("totals", {}).items() if k in TOTALS)
    return (
        f"<!DOCTYPE html><html lang=ru><head><meta charset=utf-8><title>Заявка №{_cell(data.get('number'))}</title>"
        f"<style>{STYLE}</style></head><body><h1>Финансовая заявка №{_cell(data.get('number'))}</h1>"
        f"<table>{rows}</table>"
        "<table><tr><th>№</th><th>Наименование</th><th>Производитель</th><th>Модель</th><th>Кол-во</th><th>Ед.</th>"
        f"<th>Цена</th><th>Сумма</th></tr>{items}</table>"
        f"<table>{totals}</table>"
        "<p>Заявитель: ____________________ &nbsp; Утверждаю: ____________________</p></body></html>")
