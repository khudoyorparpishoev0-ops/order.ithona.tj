"""Слушатели событий. Источник — журнал аудита (каждая команда пишет событие) и слушатель передач казначейства.

Правила адресации:
- директор получает события, требующие его решения или внимания;
- сотрудник получает только события по собственным объектам (своя заявка, свой запрос корректировки);
- событие по конфиденциальному объекту уходит только директору.
Любая ошибка здесь гасится: уведомление не может откатить финансовую команду."""
import logging

from django.utils import timezone

from apps.core.context import company_context

from .models import Kind, Severity
from .services import ceo_ids, safe_notify

log = logging.getLogger(__name__)

SECURITY_ACTIONS = frozenset({"security.access_denied", "security.foreign_object", "security.document_access_denied",
                              "security.document_integrity_failed"})
DECISIONS = {"request.approved": Kind.REQUEST_APPROVED, "request.returned": Kind.REQUEST_RETURNED,
             "request.rejected": Kind.REQUEST_REJECTED}


def _request(company_id, request_id):
    """Заявка для адресации — в контексте директора компании (сам текст уведомления данных заявки не содержит)."""
    from apps.requests import selectors as request_selectors

    with company_context(company_id, None, "CEO"):
        return request_selectors.get_request(request_id)


def _for_ceo(ev, kind, severity=Severity.INFO, params=None, object_type=None, object_id=None, dedup_key="",
             is_confidential=False):
    recipients = [r for r in ceo_ids(ev.company_id) if r != ev.actor_id]
    return safe_notify(company_id=ev.company_id, recipient_ids=recipients, kind=kind, severity=severity,
                       params=params or {}, object_type=object_type or ev.object_type,
                       object_id=object_id or ev.object_id, dedup_key=dedup_key, is_confidential=is_confidential)


def _request_submitted(ev):
    req = _request(ev.company_id, ev.object_id)
    if req is None:
        return
    _for_ceo(ev, Kind.REQUEST_SUBMITTED, params={"number": req.number})
    if req.project_id and req.budget_item:
        from apps.projects import services as project_services
        from apps.requests import selectors as request_selectors

        with company_context(ev.company_id, None, "CEO"):
            amount = request_selectors.to_base(req, req.requested_amount)
            check = project_services.check_budget(req.project_id, req.budget_item, amount, exclude_request_id=req.pk)
        if check.state in ("EXCEEDED", "WARN"):
            _for_ceo(ev, Kind.BUDGET_EXCEEDED if check.state == "EXCEEDED" else Kind.BUDGET_WARNING,
                     severity=Severity.WARNING, params={"number": req.number, "budget_item": req.budget_item},
                     dedup_key=f"budget:{req.pk}:{check.state}:{ev.seq}")


def _request_decided(ev):
    req = _request(ev.company_id, ev.object_id)
    if req is None:
        return
    recipients = {req.initiator_id, req.responsible_id} - {ev.actor_id}
    safe_notify(company_id=ev.company_id, recipient_ids=list(recipients), kind=DECISIONS[ev.action],
                params={"number": req.number}, object_type="payment_request", object_id=req.pk)


def _close_refused(ev):
    if "missing_required_documents" not in (ev.data or {}).get("blockers", []):
        return
    req = _request(ev.company_id, ev.object_id)
    if req is None:
        return
    day = timezone.localdate().isoformat()
    safe_notify(company_id=ev.company_id, recipient_ids=[req.initiator_id, req.responsible_id],
                kind=Kind.DOCUMENTS_MISSING, severity=Severity.WARNING, params={"number": req.number},
                object_type="payment_request", object_id=req.pk, dedup_key=f"docs-missing:{req.pk}:{day}")


def _with_number(ev, kind, severity=Severity.INFO):
    req = _request(ev.company_id, ev.object_id)
    if req is not None:
        _for_ceo(ev, kind, severity=severity, params={"number": req.number})


def _adjustment(ev):
    from apps.adjustments import selectors as adjustment_selectors

    ceo = next(iter(ceo_ids(ev.company_id)), None)
    if ceo is None:
        return None
    with company_context(ev.company_id, ceo, "CEO"):
        try:
            return adjustment_selectors.get_adjustment(ev.company_id, ceo, ev.object_id)
        except Exception:  # noqa: BLE001 — корректировка недоступна: уведомления не будет
            return None


def _adjustment_requested(ev):
    adj = _adjustment(ev)
    if adj is not None:
        _for_ceo(ev, Kind.ADJUSTMENT_REQUESTED, params={"number": adj.number}, object_type="adjustment",
                 is_confidential=bool(getattr(adj, "is_confidential", False)))


def _adjustment_decided(ev):
    adj = _adjustment(ev)
    if adj is None or adj.requested_by_id == ev.actor_id:
        return
    safe_notify(company_id=ev.company_id, recipient_ids=[adj.requested_by_id], kind=Kind.ADJUSTMENT_DECIDED,
                params={"number": adj.number, "status": adj.status}, object_type="adjustment", object_id=adj.pk,
                is_confidential=bool(getattr(adj, "is_confidential", False)))


def _security(ev):
    if ev.company_id is None:
        return
    hour = timezone.now().strftime("%Y%m%d%H")
    _for_ceo(ev, Kind.SECURITY_ACCESS_DENIED, severity=Severity.CRITICAL,
             params={"actor_role": ev.actor_role, "event": ev.action}, object_type="user",
             object_id=str(ev.actor_id or ""), dedup_key=f"sec:{ev.action}:{ev.actor_id}:{hour}")


def _report_exported(ev):
    """Экспорт отчёта не директором — событие безопасности (REPORTS_SPEC §1.1). Свои выгрузки директору не шлём."""
    if ev.actor_role == "CEO":
        return
    _for_ceo(ev, Kind.REPORT_EXPORTED, severity=Severity.WARNING,
             params={"actor_role": ev.actor_role, "report": ev.object_id}, object_type="user",
             object_id=str(ev.actor_id or ""))


RULES = {
    "reports.exported": _report_exported,
    "request.submitted": _request_submitted,
    "request.approved": _request_decided,
    "request.returned": _request_decided,
    "request.rejected": _request_decided,
    "request.additional_requested": lambda ev: _with_number(ev, Kind.REQUEST_ADDITIONAL_REQUESTED),
    "request.payment_over_limit": lambda ev: _with_number(ev, Kind.REQUEST_OVER_LIMIT, Severity.WARNING),
    "request.submitted_for_verification": lambda ev: _with_number(ev, Kind.DOCUMENTS_TO_VERIFY),
    "request.close_refused": _close_refused,
    "treasury.cash_discrepancy": lambda ev: _for_ceo(ev, Kind.CASH_DISCREPANCY, Severity.CRITICAL,
                                                     params={"day": (ev.data or {}).get("day", "")}),
    "adjustments.requested": _adjustment_requested,
    "adjustments.approved_and_posted": _adjustment_decided,
    "adjustments.rejected": _adjustment_decided,
}


def on_audit_event(instance):
    """Слушатель audit.hooks: вызывается после сохранения события, в транзакции команды."""
    if instance.company_id is None:
        return
    rule = RULES.get(instance.action) or (_security if instance.action in SECURITY_ACTIONS else None)
    if rule is None:
        return
    try:
        rule(instance)
    except Exception:  # noqa: BLE001 — уведомление не может сорвать команду
        log.exception("notification rule failed: %s", instance.action)


def on_transfer_event(event, info) -> None:
    """Расхождение при получении передачи → директору. Сумм и счетов в уведомлении нет."""
    if event != "DISCREPANCY":
        return
    try:
        safe_notify(company_id=info.company_id, recipient_ids=ceo_ids(info.company_id),
                    kind=Kind.TRANSFER_DISCREPANCY, severity=Severity.CRITICAL, params={"number": info.number},
                    object_type="transfer", object_id=info.id, dedup_key=f"transfer-disc:{info.id}")
    except Exception:  # noqa: BLE001
        log.exception("transfer notification failed")
