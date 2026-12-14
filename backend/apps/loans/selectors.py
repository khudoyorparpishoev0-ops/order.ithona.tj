"""Чтение займов. Только CEO: для остальных ролей наборы пусты."""
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from apps.core.context import current_role
from apps.core.timeutils import business_today

from .models import Loan, LoanOperation

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
SOURCE = "loan"


def visible_loans():
    return Loan.objects.all() if current_role() == "CEO" else Loan.objects.none()


def schedule_state(loan, today: dt.date | None = None) -> list[dict]:
    """График с разнесением фактических платежей по строкам в порядке срока (тело и проценты отдельно)."""
    today = today or business_today()
    left_p, left_i = loan.principal_repaid, loan.interest_paid
    rows = []
    for ln in loan.schedule.all():
        paid_p, paid_i = min(left_p, ln.principal), min(left_i, ln.interest)
        left_p, left_i = left_p - paid_p, left_i - paid_i
        open_p, open_i = ln.principal - paid_p, ln.interest - paid_i
        rows.append({"id": ln.pk, "due_date": ln.due_date, "principal": ln.principal, "interest": ln.interest,
                     "principal_paid": paid_p, "interest_paid": paid_i,
                     "overdue": ln.due_date < today and (open_p > 0 or open_i > 0)})
    return rows


def overdue(loan, today: dt.date | None = None) -> dict:
    """Просрочка: неоплаченные плановые платежи с прошедшим сроком; без графика — весь остаток после due_date."""
    today = today or business_today()
    rows = schedule_state(loan, today)
    if rows:
        late = [r for r in rows if r["overdue"]]
        principal = min(sum((r["principal"] - r["principal_paid"] for r in late), ZERO), loan.outstanding_principal)
        interest = sum((r["interest"] - r["interest_paid"] for r in late), ZERO)
        since = min((r["due_date"] for r in late), default=None)
    else:
        is_late = loan.due_date < today
        principal = loan.outstanding_principal if is_late else ZERO
        interest = loan.interest_due if is_late else ZERO
        since = loan.due_date if is_late and (principal > 0 or interest > 0) else None
    if loan.due_date < today:  # срок договора прошёл: просрочен весь остаток
        principal, interest = loan.outstanding_principal, max(interest, loan.interest_due)
        since = since or (loan.due_date if principal > 0 or interest > 0 else None)
    return {"principal": principal, "interest": interest, "since": since if principal > 0 or interest > 0 else None}


def suggested_interest(loan, date_to: dt.date) -> tuple[Decimal, dt.date | None]:
    """Детерминированный расчёт процентов за период (accrued_to; date_to]. Возвращает (сумма, начало периода)."""
    first = LoanOperation.objects.filter(loan=loan, kind="DRAWDOWN").order_by("op_date").first()
    if first is None:
        return ZERO, None
    start = loan.accrued_to or first.op_date
    if date_to <= start:
        return ZERO, start
    if loan.interest_method == "FIXED":
        return loan.fixed_interest, start
    if loan.interest_method != "SIMPLE":
        return ZERO, start
    # Остаток долга по дням: операция датой D меняет остаток начиная со дня D + 1.
    moves = [(op.op_date, op.amount if op.kind == "DRAWDOWN" else -op.amount)
             for op in LoanOperation.objects.filter(loan=loan, kind__in=("DRAWDOWN", "PRINCIPAL_PAYMENT"))]
    balance = sum((m for d, m in moves if d <= start), ZERO)
    points = sorted({d for d, _ in moves if start < d < date_to} | {date_to})
    total, cursor = Decimal("0"), start
    for point in points:
        total += balance * loan.interest_rate * (point - cursor).days
        balance += sum((m for d, m in moves if d == point), ZERO)
        cursor = point
    return (total / Decimal("36500")).quantize(CENT, rounding=ROUND_HALF_UP), start


def reversal_guard(entry):
    """Строгий вариант: проводка займа отдельно не сторнируется — итоги займа разошлись бы с книгой."""
    if (entry.source_type or "") == SOURCE:
        return "Проводки по займам корректировкой пока не сторнируются"
    return None


def period_close_issues(company_id, period_type, start_date, end_date) -> list:
    """WORKFLOWS §9.1 «Начислены проценты по займам» — месяц/год, предупреждение (не блокирует).
    Займ с процентами (SIMPLE/FIXED), полученный до конца периода, с непогашенным телом и начислением
    процентов не по конец периода. Сам расчёт не выполняется — только показ."""
    from apps.ledger.periods import CloseIssue

    if period_type == "DAY":
        return []
    loans = [loan for loan in Loan.unscoped.filter(company_id=company_id, interest_method__in=("SIMPLE", "FIXED"),
                                                   drawn_total__gt=0, issued_at__lte=end_date)
             if loan.drawn_total > loan.principal_repaid and (loan.accrued_to is None or loan.accrued_to < end_date)]
    if not loans:
        return []
    return [CloseIssue("loan_interest_not_accrued", "По займам не начислены проценты по конец периода",
                       len(loans), False, tuple(str(loan.pk) for loan in loans[:50]))]
