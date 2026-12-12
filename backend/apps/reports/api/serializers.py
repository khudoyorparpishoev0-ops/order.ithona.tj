"""Вывод отчётов: Decimal уходит строкой (float в финансовых данных запрещён)."""
from apps.ledger.api.common import out
from apps.reports import policies


def catalogue_out(reports) -> list[dict]:
    return [{"code": r.code, "title": r.title, "confidential": r.confidential, "uses_period": r.uses_period,
             "export_formats": list(policies.EXPORT_FORMATS)} for r in reports]


def report_out(data) -> dict:
    return out(data)
