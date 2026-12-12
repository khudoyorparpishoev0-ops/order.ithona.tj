"""Сериализация заявок. Суммы — строками (Decimal), без float. Поля зависят от роли."""
from rest_framework import serializers

from apps.core.context import current_role
from apps.documents import selectors as document_selectors
from apps.expenses.models import BudgetItem, DocType
from apps.requests import selectors, services
from apps.requests.models import Priority


def money(value):
    return None if value is None else f"{value:.2f}"


class ItemIn(serializers.Serializer):
    name = serializers.CharField(max_length=500)
    manufacturer = serializers.CharField(max_length=255, required=False, allow_blank=True)
    model = serializers.CharField(max_length=255, required=False, allow_blank=True)
    quantity = serializers.DecimalField(max_digits=20, decimal_places=4, min_value=0)
    unit = serializers.CharField(max_length=32, required=False, allow_blank=True)
    price = serializers.DecimalField(max_digits=20, decimal_places=2)


class RequestIn(serializers.Serializer):
    purpose = serializers.CharField(max_length=500)
    expense_category_id = serializers.UUIDField()
    project_id = serializers.UUIDField(required=False, allow_null=True)
    budget_item = serializers.ChoiceField(choices=BudgetItem.choices, required=False, allow_blank=True)
    supplier_id = serializers.UUIDField(required=False, allow_null=True)
    responsible_id = serializers.UUIDField(required=False, allow_null=True)
    currency = serializers.CharField(max_length=3, required=False)
    requested_amount = serializers.DecimalField(max_digits=20, decimal_places=2)
    due_date = serializers.DateField(required=False, allow_null=True)
    priority = serializers.ChoiceField(choices=Priority.choices, required=False)
    comment = serializers.CharField(required=False, allow_blank=True)
    items = ItemIn(many=True, required=False)


class ApproveIn(serializers.Serializer):
    approved_amount = serializers.DecimalField(max_digits=20, decimal_places=2, required=False)
    allow_unfunded = serializers.BooleanField(default=False)
    allow_budget_overrun = serializers.BooleanField(default=False)
    overrun_reason = serializers.CharField(required=False, allow_blank=True, default="")
    responsible_id = serializers.UUIDField(required=False, allow_null=True)
    comment = serializers.CharField(required=False, allow_blank=True, default="")


class ApproveAdditionalIn(serializers.Serializer):
    new_amount = serializers.DecimalField(max_digits=20, decimal_places=2)
    allow_unfunded = serializers.BooleanField(default=False)
    allow_budget_overrun = serializers.BooleanField(default=False)
    overrun_reason = serializers.CharField(required=False, allow_blank=True, default="")
    comment = serializers.CharField()


class PaymentIn(serializers.Serializer):
    source_money_account_id = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=20, decimal_places=2)
    paid_on = serializers.DateField(required=False)
    recipient_supplier_id = serializers.UUIDField(required=False, allow_null=True)
    performed_outside_platform = serializers.BooleanField(default=False)
    violation_reason = serializers.CharField(required=False, allow_blank=True, default="")
    confirm_not_duplicate = serializers.BooleanField(default=False)
    comment = serializers.CharField(required=False, allow_blank=True, default="")


class RefundIn(serializers.Serializer):
    money_account_id = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=20, decimal_places=2)
    received_on = serializers.DateField(required=False)
    comment = serializers.CharField(required=False, allow_blank=True, default="")


class CorrectionIn(serializers.Serializer):
    kind = serializers.ChoiceField(choices=("PAYMENT", "REFUND", "RECOGNITION"))
    operation_id = serializers.UUIDField()
    reason = serializers.CharField()


class DocumentIn(serializers.Serializer):
    source_document_id = serializers.UUIDField(required=False)
    # Файлы загружаются заранее через POST /documents/files; контрольную сумму считает сервер.
    file_ids = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=20)
    doc_type = serializers.ChoiceField(choices=DocType.choices, required=False)
    number = serializers.CharField(max_length=64, required=False, allow_blank=True)
    document_date = serializers.DateField(required=False)
    supplier_id = serializers.UUIDField(required=False, allow_null=True)
    amount = serializers.DecimalField(max_digits=20, decimal_places=2)
    document_amount = serializers.DecimalField(max_digits=20, decimal_places=2, required=False)
    currency = serializers.CharField(max_length=3, required=False)
    received_on = serializers.DateField(required=False, allow_null=True)
    confirms_receipt = serializers.BooleanField(required=False, allow_null=True, default=None)

    def validate(self, attrs):
        if not attrs.get("source_document_id") and not (attrs.get("doc_type") and attrs.get("document_date")):
            raise serializers.ValidationError("Нужны doc_type и document_date либо source_document_id")
        if not attrs.get("source_document_id") and not attrs.get("file_ids"):
            raise serializers.ValidationError({"file_ids": "Прикрепите файл документа"})
        return attrs


class AdditionalRequestIn(serializers.Serializer):
    new_amount = serializers.DecimalField(max_digits=20, decimal_places=2)
    reason = serializers.CharField()


class ReasonIn(serializers.Serializer):
    reason = serializers.CharField()


class AssignIn(serializers.Serializer):
    responsible_id = serializers.UUIDField()


class VerifyIn(serializers.Serializer):
    result = serializers.ChoiceField(choices=["VERIFIED", "DISCREPANCY"])
    received_on = serializers.DateField(required=False, allow_null=True)
    comment = serializers.CharField(required=False, allow_blank=True, default="")


def request_out(req, detail=False) -> dict:
    role = current_role()
    data = {
        "id": str(req.pk), "number": req.number, "created_at": req.created_at, "purpose": req.purpose,
        "initiator_id": str(req.initiator_id), "responsible_id": str(req.responsible_id),
        "project_id": req.project_id and str(req.project_id), "budget_item": req.budget_item,
        "expense_category_id": str(req.expense_category_id), "supplier_id": req.supplier_id and str(req.supplier_id),
        "currency": req.currency, "requested_amount": money(req.requested_amount),
        "approved_amount": money(req.approved_amount), "due_date": req.due_date, "priority": req.priority,
        "comment": req.comment, "approval_status": req.approval_status, "payment_status": req.payment_status,
        "document_status": req.document_status, "is_closed": req.is_closed, "closed_at": req.closed_at,
        "close_mode": req.close_mode,
        "totals": {k: money(v) for k, v in selectors.totals(req).items()},
    }
    data["additional_approval_request"] = None if req.additional_requested_amount is None else {
        "new_amount": money(req.additional_requested_amount), "reason": req.additional_request_reason,
        "requested_by": str(req.additional_requested_by_id), "requested_at": req.additional_requested_at}
    data["verification_requested_at"] = req.verification_requested_at
    if role in ("CEO", "ACCOUNTANT"):
        data["has_over_limit"] = req.has_over_limit
    if role == "CEO":
        data["funding_mode"] = req.funding_mode
        data["budget_overrun"] = req.budget_overrun
    if role == "ACCOUNTANT":
        data["can_self_close"] = services.can_self_close(req)
    if detail:
        data["items"] = [
            {"name": i.name, "manufacturer": i.manufacturer, "model": i.model, "quantity": f"{i.quantity:.4f}",
             "unit": i.unit, "price": money(i.price), "total": money(i.total)} for i in req.items.all()]
        data["history"] = [
            {"action": e.action, "actor_id": str(e.actor_id), "comment": e.comment, "at": e.created_at,
             "amount_before": money(e.amount_before), "amount_after": money(e.amount_after)}
            for e in req.events.all()]
    return data


def payment_out(p) -> dict:
    data = {"id": str(p.pk), "amount": money(p.amount), "currency": p.currency, "paid_on": p.paid_on,
            "paid_by": str(p.paid_by_id), "over_limit": p.over_limit, "comment": p.comment,
            "supplier_id": str(p.supplier_id), "is_reversed": _reversed(p)}
    # Счёт-источник конфиденциальной оплаты (1005/1010) существует только для директора.
    if current_role() == "CEO" or not p.is_confidential:
        data["source_kind"] = p.source_kind
        data["source_money_account_id"] = str(p.money_account_id)
    if current_role() == "CEO":
        data["journal_entry_id"] = str(p.entry_id)
        data["violation_reason"] = p.violation_reason
    return data


def refund_out(r) -> dict:
    return {"id": str(r.pk), "amount": money(r.amount), "currency": r.currency, "received_on": r.received_on,
            "received_by": str(r.received_by_id), "must_return_to_cash": r.must_return_to_cash,
            "comment": r.comment, "is_reversed": _reversed(r)}


def _reversed(row) -> bool:
    """Операция сторнирована утверждённой корректировкой (исходная строка неизменяема)."""
    return getattr(row, "reversal", None) is not None


def allocation_out(a) -> dict:
    d = a.document
    rec = getattr(a, "recognition", None)
    return {"id": str(a.pk), "source_document_id": str(d.pk), "document_id": d.document_id and str(d.document_id),
            "doc_type": d.doc_type, "number": d.number, "document_date": d.document_date,
            "document_amount": money(d.amount), "amount": money(a.amount), "currency": d.currency,
            "received_on": a.received_on, "fact_date": rec.fact_date if rec else None,
            "recognition_reversed": bool(rec) and _reversed(rec),
            "confirms_receipt": a.confirms_receipt, "verification_status": a.status,
            "verified_by": a.verified_by_id and str(a.verified_by_id), "verified_at": a.verified_at,
            "registered_by": str(a.registered_by_id), "comment": a.comment,
            "files": [{"id": str(f.id), "name": f.original_name, "size": f.size, "mime": f.mime}
                      for f in document_selectors.files_of_document(d.document_id)]}


def recognition_out(r) -> dict:
    data = {"id": str(r.pk), "allocation_id": str(r.allocation_id), "amount": money(r.amount),
            "currency": r.currency, "fact_date": r.fact_date, "entry_date": r.entry_date,
            "recognized_by": str(r.recognized_by_id), "created_at": r.created_at, "is_reversed": _reversed(r)}
    if current_role() == "CEO":
        data["journal_entry_id"] = str(r.entry_id)
    return data
