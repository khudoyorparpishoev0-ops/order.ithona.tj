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


def paid_from_account(request_id, money_account_id) -> Decimal:
    """Оплачено по заявке с конкретного счёта (для расчёта подотчёта)."""
    return Payment.unscoped.filter(request_id=request_id, money_account_id=money_account_id).aggregate(
        s=Sum("amount"))["s"] or ZERO


def refunded_to_account(request_id, money_account_id) -> Decimal:
    """Возвращено поставщиком на конкретный счёт по заявке."""
    return SupplierRefund.unscoped.filter(request_id=request_id, money_account_id=money_account_id).aggregate(
        s=Sum("amount"))["s"] or ZERO


def direct_paid_net(req) -> Decimal:
    """Оплачено напрямую из касс и банка за вычетом возвратов туда же (без подотчёта)."""
    paid = Payment.unscoped.filter(request=req).exclude(source_kind="ACCOUNTABLE").aggregate(s=Sum("amount"))["s"]
    back = SupplierRefund.unscoped.filter(request=req).exclude(target_kind="ACCOUNTABLE").aggregate(
        s=Sum("amount"))["s"]
    return (paid or ZERO) - (back or ZERO)
