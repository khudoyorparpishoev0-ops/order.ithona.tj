"""Чтение заявок с фильтрацией по роли. Закрытое неотличимо от несуществующего."""
from decimal import Decimal

from django.db.models import Q, Sum

from apps.core.context import current_role, current_user_id
from apps.core.models import CompanySettings

from .models import (
    ApprovalStatus,
    DocumentAllocation,
    Payment,
    PaymentRequest,
    PaymentStatus,
    SupplierRefund,
    VerificationStatus,
)

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def visible_requests():
    """CEO — все; бухгалтер — свои и назначенные; кассир — утверждённые открытые и свои; остальные — свои."""
    return visible_requests_for(current_role(), current_user_id())


def visible_requests_for(role, uid):
    qs = PaymentRequest.objects.all()
    if role == "CEO":
        return qs
    own = Q(initiator_id=uid) | Q(responsible_id=uid)
    if role == "CASHIER":
        return qs.filter(own | Q(approval_status=ApprovalStatus.APPROVED, is_closed=False))
    return qs.filter(own)


def get_request(request_id):
    return visible_requests().filter(pk=request_id).first()


def to_base(req, amount) -> Decimal:
    return (Decimal(amount) * req.base_rate).quantize(CENT)


def occupancy_base(req) -> Decimal:
    """Решение №28: max(утверждено, оплачено, признано); отменённая/закрытая — max(оплачено, признано).
    Возврат поставщика уменьшает «оплачено», сторно — «признано». Неутверждённая заявка бюджет не занимает."""
    used = max(req.paid_base, req.recognized_base, ZERO)
    if req.approval_status == ApprovalStatus.APPROVED and not req.is_closed:
        return max(to_base(req, req.approved_amount or ZERO), used)
    return used


def budget_occupancy(project_id, budget_item, exclude_request_id=None) -> Decimal:
    """Провайдер для projects.check_budget: занятость статьи бюджета в TJS."""
    qs = PaymentRequest.unscoped.filter(project_id=project_id, budget_item=budget_item).exclude(
        approval_status__in=[ApprovalStatus.DRAFT, ApprovalStatus.SUBMITTED, ApprovalStatus.RETURNED],
        paid_total=0, recognized_total=0)
    if exclude_request_id:
        qs = qs.exclude(pk=exclude_request_id)
    return sum((occupancy_base(r) for r in qs), ZERO)


def pending_documents(req) -> Decimal:
    return DocumentAllocation.objects.filter(
        request=req, status=VerificationStatus.PENDING_VERIFICATION).aggregate(s=Sum("amount"))["s"] or ZERO


def self_close_limit() -> Decimal:
    row = CompanySettings.objects.first()
    return row.accountant_self_close_limit if row else ZERO


def totals(req) -> dict:
    """Показатели заявки (CLAUDE.md §10, API §8.1). Тождество: признано = оплачено − 1210 + 2010."""
    approved = req.approved_amount or ZERO
    data = {
        "approved": approved,
        "paid": req.paid_net,
        "remaining_to_pay": max(approved - req.paid_net, ZERO),
    }
    if current_role() in ("REQUESTER", "CHIEF_ENGINEER"):
        return data
    data.update(
        expense_recognized=req.recognized_total,
        documents_pending_verification=pending_documents(req),
        paid_without_verified_documents=req.prepaid,
        recognized_unpaid=req.payable,
        refunded=req.refunded_total,
        over_limit=max(req.paid_net - approved, ZERO) if req.approved_amount is not None else ZERO,
    )
    return data


def active_payments(**filters):
    """Оплаты без сторнированных по корректировке (сторно — запись OperationReversal; исходная строка неизменяема).
    Без фильтра RLS-контекста компании: вызывающий обязан ограничить выборку заявкой или компанией."""
    return Payment.unscoped.filter(reversal__isnull=True, **filters)


def active_refunds(**filters):
    return SupplierRefund.unscoped.filter(reversal__isnull=True, **filters)


def active_recognitions(**filters):
    from .models import ExpenseRecognition

    return ExpenseRecognition.unscoped.filter(reversal__isnull=True, **filters)


def paid_from_account(request_id, money_account_id) -> Decimal:
    """Оплачено по заявке с конкретного счёта (для расчёта подотчёта)."""
    return active_payments(request_id=request_id, money_account_id=money_account_id).aggregate(
        s=Sum("amount"))["s"] or ZERO


def refunded_to_account(request_id, money_account_id) -> Decimal:
    """Возвращено поставщиком на конкретный счёт по заявке."""
    return active_refunds(request_id=request_id, money_account_id=money_account_id).aggregate(
        s=Sum("amount"))["s"] or ZERO


def direct_paid_net(req) -> Decimal:
    """Оплачено напрямую из касс и банка за вычетом возвратов туда же (без подотчёта)."""
    paid = active_payments(request=req).exclude(source_kind="ACCOUNTABLE").aggregate(s=Sum("amount"))["s"]
    back = active_refunds(request=req).exclude(target_kind="ACCOUNTABLE").aggregate(s=Sum("amount"))["s"]
    return (paid or ZERO) - (back or ZERO)


def period_close_issues(company_id, period_type, start_date, end_date) -> list:
    """Пункты чек-листа закрытия периода от модуля заявок (ТЗ п. 27). Ничего не скрывается:
    расхождения документов блокируют закрытие, остальное показывается как переходящее в следующий период."""
    from apps.ledger.periods import CloseIssue

    issues = []
    base = PaymentRequest.unscoped.filter(company_id=company_id)
    discrepancies = DocumentAllocation.unscoped.filter(company_id=company_id, status=VerificationStatus.DISCREPANCY)
    if discrepancies.exists():
        issues.append(CloseIssue("request_document_discrepancies", "Есть неурегулированные расхождения по документам",
                                 discrepancies.count(), True,
                                 tuple(discrepancies.values_list("request_id", flat=True)[:50])))
    if period_type == "DAY":
        return issues
    over = active_payments(company_id=company_id, over_limit=True, paid_on__gte=start_date, paid_on__lte=end_date)
    # WORKFLOWS §9.1: «Нет оплат over_limit без решения CEO» — блокирует. Решение CEO — дополнительное утверждение
    # заявки (WORKFLOWS §3, ACCOUNTING_RULES `PAY_*`+`over_limit`): пока заявка OVERPAID, решения нет.
    pending_over = over.filter(request__payment_status=PaymentStatus.OVERPAID)
    if pending_over.exists():
        issues.append(CloseIssue("payments_over_limit_without_ceo_decision",
                                 "Есть оплаты сверх утверждённой суммы без решения директора", pending_over.count(),
                                 True, tuple(pending_over.values_list("request_id", flat=True)[:50])))
    decided_over = over.exclude(request__payment_status=PaymentStatus.OVERPAID)
    if decided_over.exists():
        issues.append(CloseIssue("payments_over_limit", "Оплаты сверх утверждённой суммы (решение директора есть)",
                                 decided_over.count(), False,
                                 tuple(decided_over.values_list("request_id", flat=True)[:50])))
    open_requests = base.filter(approval_status=ApprovalStatus.APPROVED, is_closed=False,
                                created_at__date__lte=end_date)
    if open_requests.exists():
        issues.append(CloseIssue("requests_not_closed", "Есть утверждённые незакрытые заявки (переходят в следующий "
                                 "период)", open_requests.count(), False,
                                 tuple(open_requests.values_list("pk", flat=True)[:50])))
    pending = DocumentAllocation.unscoped.filter(company_id=company_id,
                                                 status=VerificationStatus.PENDING_VERIFICATION)
    if pending.exists():
        issues.append(CloseIssue("documents_pending_verification", "Есть документы, ожидающие проверки",
                                 pending.count(), False, tuple(pending.values_list("request_id", flat=True)[:50])))
    prepaid = base.filter(prepaid_base__gt=0)
    if prepaid.exists():
        issues.append(CloseIssue("paid_without_verified_documents", "Оплачено без проверенных документов "
                                 "(сальдо 1210)", prepaid.count(), False,
                                 tuple(prepaid.values_list("pk", flat=True)[:50])))
    payable = base.filter(payable_base__gt=0)
    if payable.exists():
        issues.append(CloseIssue("recognized_unpaid", "Расход признан, но не оплачен (сальдо 2010)", payable.count(),
                                 False, tuple(payable.values_list("pk", flat=True)[:50])))
    return issues


def request_entry_kind(entry):
    """К какой операции заявки относится проводка: PAYMENT / REFUND / RECOGNITION / OFFSET / OTHER / None."""
    from .models import ExpenseRecognition, OperationReversal, SupplierOffset

    scope = {"company_id": entry.company_id, "entry_id": entry.pk}
    if Payment.unscoped.filter(**scope).exists():
        return "PAYMENT"
    if SupplierRefund.unscoped.filter(**scope).exists():
        return "REFUND"
    if ExpenseRecognition.unscoped.filter(**scope).exists():
        return "RECOGNITION"
    if (SupplierOffset.unscoped.filter(**scope).exists()
            or OperationReversal.unscoped.filter(company_id=entry.company_id, unoffset_entry_id=entry.pk).exists()):
        return "OFFSET"
    return "OTHER" if entry.source_type == "payment_request" else None


# Обработчик заявок подключён к корректировкам (adjustments.hooks.register_reversal_handler, apps.py):
# сторно операции заявки и пересчёт её показателей идут одной транзакцией. False — аварийный запрет.
reversal_handler_connected = True


def reversal_guard(entry):
    """Проводки заявок (оплата, признание расхода, зачёт, возврат) меняют показатели заявки и занятость бюджета.
    Сторно без пересчёта заявки развело бы их с книгой. Оплата, возврат поставщика и признание расхода
    сторнируются только вместе с обработчиком заявок; зачёт аванса пересчитывается автоматически и отдельно
    не сторнируется."""
    kind = request_entry_kind(entry)
    if kind is None:
        return None
    if kind in ("OFFSET", "OTHER"):
        return "Зачёт аванса по заявке пересчитывается автоматически и отдельно не сторнируется"
    if not reversal_handler_connected:
        return "Операция по заявке исправляется командами заявки, а не общим сторно"
    if entry.source_type != "payment_request":
        # обработчик заявок вызывается по source_type проводки; без него книга разошлась бы с заявкой
        return "Операция по заявке исправляется командами заявки, а не общим сторно"
    req = PaymentRequest.unscoped.filter(company_id=entry.company_id, pk=_request_id_of(entry, kind)).first()
    if req is not None and req.is_closed:
        return "Заявка закрыта: сначала директор должен открыть её повторно"
    return None


def _request_id_of(entry, kind):
    from .models import ExpenseRecognition

    model = {"PAYMENT": Payment, "REFUND": SupplierRefund, "RECOGNITION": ExpenseRecognition}[kind]
    return model.unscoped.filter(company_id=entry.company_id, entry_id=entry.pk).values_list(
        "request_id", flat=True).first()


def project_finance_by_item(company_id, project_id) -> dict:
    """Карточка проекта (канон §9.5, D-39): показатели заявок проекта по статьям бюджета в TJS.
    Тот же отбор заявок и та же формула, что и в занятости бюджета (budget_occupancy, FINANCIAL_MODEL п. 7.3),
    поэтому сумма occupancy по статье совпадает с проверкой лимита при утверждении заявки."""
    from apps.treasury import selectors as treasury_selectors

    qs = PaymentRequest.unscoped.filter(company_id=company_id, project_id=project_id).exclude(
        approval_status__in=[ApprovalStatus.DRAFT, ApprovalStatus.SUBMITTED, ApprovalStatus.RETURNED],
        paid_total=0, recognized_total=0)
    reqs = list(qs)
    reserved = treasury_selectors.active_reservation_amounts(company_id, [r.pk for r in reqs])
    pending = dict(DocumentAllocation.unscoped.filter(
        company_id=company_id, request__in=[r.pk for r in reqs],
        status=VerificationStatus.PENDING_VERIFICATION).values_list("request_id").annotate(s=Sum("amount")))
    keys = ("requests_count", "approved", "paid", "expense_recognized", "documents_pending_verification",
            "paid_without_verified_documents", "recognized_unpaid", "reserved", "occupancy",
            "breakdown_recognized", "breakdown_paid_ahead", "breakdown_approved_unexecuted")
    out: dict = {}
    for r in reqs:
        row = out.setdefault(r.budget_item, {k: ZERO for k in keys})
        active = r.approval_status == ApprovalStatus.APPROVED and not r.is_closed
        a = to_base(r, r.approved_amount or ZERO) if active else ZERO
        n, e = max(r.paid_base, ZERO), max(r.recognized_base, ZERO)
        row["requests_count"] += 1
        row["approved"] += a
        row["paid"] += n
        row["expense_recognized"] += e
        row["documents_pending_verification"] += to_base(r, pending.get(r.pk, ZERO))
        row["paid_without_verified_documents"] += r.prepaid_base
        row["recognized_unpaid"] += r.payable_base
        row["reserved"] += to_base(r, reserved.get(r.pk, ZERO))
        row["occupancy"] += occupancy_base(r)
        row["breakdown_recognized"] += e
        row["breakdown_paid_ahead"] += max(n - e, ZERO)
        row["breakdown_approved_unexecuted"] += max(a - max(n, e), ZERO)
    for row in out.values():
        row["requests_count"] = int(row["requests_count"])
    return out
