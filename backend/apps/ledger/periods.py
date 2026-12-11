"""Проверки перед закрытием периода (docs/WORKFLOWS.md §9.1). Модули-владельцы регистрируют свои через hooks."""
import calendar
import datetime as dt
from dataclasses import asdict, dataclass
from decimal import Decimal

from django.db.models import Q, Sum

from .exceptions import LedgerError
from .models import EntryLine, FiscalPeriod, OpeningMode, OpeningSource, PeriodStatus, PeriodType, Side


@dataclass(frozen=True)
class CloseIssue:
    code: str
    title: str
    count: int
    blocking: bool
    items: tuple = ()  # идентификаторы/подписи исходных объектов (не более 50)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["items"] = [str(i) for i in self.items[:50]]
        return d


def period_bounds(period_type: str, start_date: dt.date) -> tuple[dt.date, dt.date]:
    """Канонические границы периода по дате начала."""
    if period_type == PeriodType.DAY:
        return start_date, start_date
    if period_type == PeriodType.MONTH:
        if start_date.day != 1:
            raise LedgerError("Месяц начинается с первого числа")
        return start_date, start_date.replace(day=calendar.monthrange(start_date.year, start_date.month)[1])
    if period_type == PeriodType.YEAR:
        if (start_date.month, start_date.day) != (1, 1):
            raise LedgerError("Год начинается с 1 января")
        return start_date, dt.date(start_date.year, 12, 31)
    raise LedgerError("Недопустимый тип периода")


def builtin_checks(company_id, period_type, start_date, end_date) -> list[CloseIssue]:
    issues = []
    sums = EntryLine.unscoped.filter(company_id=company_id, entry_date__lte=end_date).aggregate(
        d=Sum("amount_base", filter=Q(side=Side.DEBIT)), c=Sum("amount_base", filter=Q(side=Side.CREDIT)))
    if (sums["d"] or Decimal("0")) != (sums["c"] or Decimal("0")):
        issues.append(CloseIssue("ledger_unbalanced", "Главная книга не сбалансирована", 1, True))
    if period_type == PeriodType.YEAR:
        closed = set(FiscalPeriod.unscoped.filter(
            company_id=company_id, period_type=PeriodType.MONTH, status=PeriodStatus.CLOSED,
            start_date__gte=start_date, start_date__lte=end_date, money_account_id__isnull=True,
        ).values_list("start_date", flat=True))
        missing = [dt.date(start_date.year, m, 1) for m in range(1, 13) if dt.date(start_date.year, m, 1) not in closed]
        if missing:
            issues.append(CloseIssue("months_not_closed", "Не все месяцы года закрыты", len(missing), True,
                                     tuple(d.strftime("%Y-%m") for d in missing)))
        source = OpeningSource.unscoped.filter(company_id=company_id).first()
        if start_date.year == 2026 and source is not None and source.mode == OpeningMode.PROVISIONAL:
            # Канон §9.3: 2026 год закрывается после проведения истории либо после решения директора
            # «без истории» — иначе закрывающая проводка свернула бы временные остатки.
            issues.append(CloseIssue("opening_source_provisional", "Источник остатков — временный: 2026 год "
                                     "закрывается после проведения истории или решения «без истории»", 1, True))
    return issues
