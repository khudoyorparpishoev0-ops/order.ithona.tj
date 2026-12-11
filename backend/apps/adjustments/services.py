"""Корректировки: запрос → утверждение директором → сторно/корректирующая проводка (канон §1.3, ТЗ §26).

Утверждение и проведение — одна транзакция: REQUESTED → APPROVED → проводки → POSTED. Ошибка проведения
откатывает и утверждение. Порядок блокировок (канон §1.5): блокировки владельца объекта
(adjustments.hooks, payment_request → budget) → денежные счета → строка корректировки.
"""
import datetime as dt
import uuid
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core.numbering import next_number
from apps.ledger import hooks as ledger_hooks
from apps.ledger import services as ledger
from apps.ledger.exceptions import AdjustmentNotApproved, IdempotencyConflict
from apps.ledger.models import EntryLine, EntryStatus, JournalEntry
from apps.ledger.periods import CloseIssue
from apps.ledger.services import ANALYTIC_FIELDS, Line, business_today
from apps.treasury import selectors as treasury_selectors
from apps.treasury import services as treasury
from apps.treasury.models import ReconciliationStatus, TransferStatus

from . import hooks as owner_hooks
from .exceptions import AdjustmentError, InvalidState, NotAdjustable, NotFound
from .models import AdjustmentKind, AdjustmentRequest, AdjustmentStatus, TargetType
from .policies import can_request, is_ceo

LINE_FIELDS = ("account", "side", "amount", "currency", "amount_base", "fx_rate", *ANALYTIC_FIELDS)
MONEY_FIELDS = ("amount", "amount_base", "fx_rate")
UUID_FIELDS = tuple(f for f in ANALYTIC_FIELDS if f != "budget_item")


def _s(value):
    return None if value is None else str(value)


def _line_dict(ln) -> dict:
    return {"account": ln.account_code, "side": ln.side, "amount": _s(ln.amount), "currency": ln.currency,
            "amount_base": _s(ln.amount_base), "fx_rate": _s(ln.fx_rate),
            **{f: (_s(getattr(ln, f)) or None) for f in ANALYTIC_FIELDS}}


def parse_lines(raw) -> list[Line]:
    """Строки корректирующей проводки из «стало». Деньги — только строками/Decimal, float отклоняется."""
    if not isinstance(raw, list) or not raw:
        raise AdjustmentError("Не заданы строки корректирующей проводки")
    lines = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - set(LINE_FIELDS):
            raise AdjustmentError("Недопустимые поля строки проводки")
        data = {}
        for f in LINE_FIELDS:
            value = item.get(f)
            if value in (None, ""):
                continue
            try:
                if f in MONEY_FIELDS:
                    if isinstance(value, float):
                        raise AdjustmentError("float запрещён для денежных сумм")
                    value = Decimal(str(value))
                elif f in UUID_FIELDS:
                    value = uuid.UUID(str(value))
            except (ArithmeticError, ValueError) as exc:
                raise AdjustmentError(f"Недопустимое значение поля {f}") from exc
            data[f] = value
        if "account" not in data or "side" not in data or "amount" not in data:
            raise AdjustmentError("В строке проводки нужны account, side, amount")
        lines.append(Line(**data))
    return lines


# ---------------------------------------------------------------- цели корректировки

def _entry_target(company_id, actor_id, target_id) -> JournalEntry:
    qs = JournalEntry.unscoped.filter(company_id=company_id, pk=target_id)
    if not is_ceo():
        qs = qs.filter(is_confidential=False, created_by_id=actor_id)
    entry = qs.first()
    if entry is None:
        raise NotFound("Операция не найдена")
    return entry


def _entry_lines(entry):
    return list(EntryLine.unscoped.filter(company_id=entry.company_id, entry=entry).order_by("line_no"))


def _check_entry_adjustable(entry):
    if entry.status != EntryStatus.POSTED:
        raise NotAdjustable("Проводка уже сторнирована")
    if entry.operation_type == "REVERSAL":
        raise NotAdjustable("Сторнирующая проводка не корректируется")
    blocked = ledger_hooks.reversal_block_reason(entry)
    if blocked:
        raise NotAdjustable(blocked)


def _describe_entry(company_id, actor_id, target_id, corrected):
    entry = _entry_target(company_id, actor_id, target_id)
    _check_entry_adjustable(entry)
    original = {"number": entry.number, "fiscal_year": entry.fiscal_year, "entry_date": str(entry.entry_date),
                "fact_date": _s(entry.fact_date), "operation_type": entry.operation_type,
                "description": entry.description, "lines": [_line_dict(ln) for ln in _entry_lines(entry)]}
    corrected = dict(corrected or {})
    if set(corrected) - {"lines", "description"}:
        raise AdjustmentError("Для проводки допустимы только поля lines и description")
    if corrected.get("lines"):
        ledger.check_lines(company_id, parse_lines(corrected["lines"]))
        kind = AdjustmentKind.CORRECTION
    else:
        corrected, kind = {}, AdjustmentKind.REVERSAL
    return kind, original, corrected, entry.is_confidential


def _describe_reconciliation(company_id, actor_id, target_id, corrected):
    rec = treasury.reconciliation_for_adjustment(company_id=company_id, actor_id=actor_id, reconciliation_id=target_id)
    if rec.status != ReconciliationStatus.DISCREPANCY:
        raise NotAdjustable("По сверке нет расхождения")
    if AdjustmentRequest.unscoped.filter(company_id=company_id, target_type=TargetType.CASH_RECONCILIATION,
                                         target_id=rec.pk, status=AdjustmentStatus.POSTED).exists():
        raise NotAdjustable("Расхождение сверки уже урегулировано")
    kind = AdjustmentKind.CASH_SHORTAGE if rec.difference < 0 else AdjustmentKind.CASH_SURPLUS
    original = {"money_account_id": str(rec.money_account_id), "day": str(rec.day),
                "calculated": str(rec.calculated), "actual": str(rec.actual), "difference": str(rec.difference)}
    return kind, original, {"amount": str(abs(rec.difference)), "balance_after": str(rec.actual)}, rec.is_confidential


def _describe_transfer(company_id, actor_id, target_id, corrected):
    t = treasury_selectors.get_transfer(company_id, actor_id, target_id)
    if t.status != TransferStatus.DISCREPANCY or t.discrepancy_resolution:
        raise NotAdjustable("По передаче нет неурегулированного расхождения")
    resolution = (corrected or {}).get("resolution")
    if resolution not in ("RETURN", "LOSS"):
        raise AdjustmentError("Укажите решение по расхождению: RETURN или LOSS")
    original = {"number": t.number, "amount": str(t.amount), "received_amount": str(t.received_amount),
                "difference": str(t.amount - t.received_amount), "currency": t.currency}
    return AdjustmentKind.TRANSFER_DISCREPANCY, original, {"resolution": resolution}, t.is_confidential


DESCRIBE = {TargetType.JOURNAL_ENTRY: _describe_entry, TargetType.CASH_RECONCILIATION: _describe_reconciliation,
            TargetType.TRANSFER: _describe_transfer}


# ---------------------------------------------------------------- команды

@transaction.atomic
def request_adjustment(*, company_id, actor_id, target_type, target_id, reason, idempotency_key,
                       corrected_data=None) -> AdjustmentRequest:
    if not can_request():
        raise NotFound("Раздел не найден")
    if not idempotency_key:
        raise AdjustmentError("Не задан ключ идемпотентности")
    if not reason or not reason.strip():
        raise AdjustmentError("Не указана причина корректировки")
    if target_type not in DESCRIBE:
        raise AdjustmentError("Недопустимый тип объекта корректировки")
    found = AdjustmentRequest.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key).first()
    if found is not None:
        if (found.target_type, found.target_id, found.requested_by_id) != (target_type, target_id, actor_id):
            raise IdempotencyConflict("Ключ идемпотентности уже использован с другим содержимым")
        return found
    kind, original, corrected, confidential = DESCRIBE[target_type](company_id, actor_id, target_id, corrected_data)
    try:
        with transaction.atomic():
            adj = AdjustmentRequest.unscoped.create(
                company_id=company_id, number=next_number("adjustment", 0, company_id), target_type=target_type,
                target_id=target_id, kind=kind, reason=reason.strip(), original_data=original,
                corrected_data=corrected, requested_by_id=actor_id, is_confidential=confidential,
                idempotency_key=idempotency_key)
    except IntegrityError as exc:
        if "adjustment_one_open_per_target" in str(exc):
            raise InvalidState("По этому объекту уже есть нерассмотренная корректировка") from exc
        if "adjustment_idem_unique" in str(exc):
            raise IdempotencyConflict("Ключ идемпотентности уже использован") from exc
        raise
    audit.record("adjustments.requested", company_id=company_id, actor_id=actor_id, object_type="adjustment",
                 object_id=str(adj.pk), data={"kind": kind, "target_type": target_type, "target_id": str(target_id),
                                              "reason": adj.reason})
    return adj


def _money_ids(company_id, adj) -> set:
    """Денежные счета, которые затронет проведение, — блокируются до строки корректировки."""
    if adj.target_type == TargetType.JOURNAL_ENTRY:
        ids = set(EntryLine.unscoped.filter(company_id=company_id, entry_id=adj.target_id,
                                            money_account_id__isnull=False).values_list("money_account_id", flat=True))
        for ln in adj.corrected_data.get("lines") or []:
            if ln.get("money_account_id"):
                ids.add(uuid.UUID(str(ln["money_account_id"])))
        return ids
    return treasury.accounts_for_adjustment(company_id=company_id, target_type=adj.target_type,
                                            target_id=adj.target_id)


def _posting_date(company_id, original_date: dt.date, money_ids) -> dt.date:
    """Исправление датируется днём исходной операции, если её период открыт; иначе — текущим днём."""
    today = business_today()
    if original_date > today or ledger.is_period_closed(company_id, original_date, money_ids):
        return today
    return original_date


def _post_entry_adjustment(adj, actor_id, money_ids):
    company_id = adj.company_id
    entry = JournalEntry.unscoped.filter(company_id=company_id, pk=adj.target_id).first()
    if entry is None:
        raise NotAdjustable("Операция не найдена")
    _check_entry_adjustable(entry)
    date = _posting_date(company_id, entry.entry_date, money_ids)
    reversal = ledger.reverse_entry(company_id=company_id, actor_id=actor_id, entry_id=entry.pk, adjustment_id=adj.pk,
                                    idempotency_key=f"adj:{adj.pk}:reversal", entry_date=date, reason=adj.reason)
    adj.reversal_entry_id = reversal.pk
    correct = None
    if adj.kind == AdjustmentKind.CORRECTION:
        correct = ledger.post_entry(
            company_id=company_id, actor_id=actor_id, operation_type="CORRECTION", entry_date=date,
            lines=parse_lines(adj.corrected_data["lines"]), idempotency_key=f"adj:{adj.pk}:correction",
            description=adj.corrected_data.get("description") or adj.reason,
            fact_date=entry.fact_date or entry.entry_date, source_type=entry.source_type, source_id=entry.source_id,
            approved_by_id=actor_id, adjustment_id=adj.pk, is_historical=entry.is_historical,
            doc_confirmation=entry.doc_confirmation, import_batch_id=entry.import_batch_id)
        adj.result_entry_id = correct.pk
    # владелец объекта пересчитывает свои показатели в этой же транзакции; его ошибка откатывает всё
    owner_hooks.run_after(company_id=company_id, actor_id=actor_id, adjustment=adj, entry=entry, reversal=reversal,
                          correction=correct)


def _post_cash_adjustment(adj, actor_id, money_ids):
    entry = treasury.post_cash_correction(company_id=adj.company_id, actor_id=actor_id,
                                          reconciliation_id=adj.target_id, adjustment_id=adj.pk, reason=adj.reason)
    adj.result_entry_id = entry.pk


def _post_transfer_adjustment(adj, actor_id, money_ids):
    t = treasury.resolve_discrepancy(
        company_id=adj.company_id, actor_id=actor_id, transfer_id=adj.target_id,
        resolution=adj.corrected_data["resolution"], adjustment_id=adj.pk,
        idempotency_key=f"adj:{adj.pk}:transfer", reason=adj.reason)
    entry = JournalEntry.unscoped.filter(company_id=adj.company_id, adjustment_id=adj.pk).first()
    adj.result_entry_id = entry.pk if entry else None
    return t


POSTERS = {TargetType.JOURNAL_ENTRY: _post_entry_adjustment, TargetType.CASH_RECONCILIATION: _post_cash_adjustment,
           TargetType.TRANSFER: _post_transfer_adjustment}


def _locked(company_id, adjustment_id) -> AdjustmentRequest:
    adj = AdjustmentRequest.unscoped.select_for_update().filter(company_id=company_id, pk=adjustment_id).first()
    if adj is None:
        raise NotFound("Корректировка не найдена")
    return adj


@transaction.atomic
def approve_adjustment(*, company_id, actor_id, adjustment_id, comment="", resolution=None) -> AdjustmentRequest:
    """Утверждение директором и проведение одной транзакцией. Повторный вызов по проведённой — без изменений.
    `resolution` — решение директора по расхождению передачи, если оно отличается от предложенного."""
    if not is_ceo():
        raise NotFound("Корректировка не найдена")
    adj = AdjustmentRequest.unscoped.filter(company_id=company_id, pk=adjustment_id).first()
    if adj is None:
        raise NotFound("Корректировка не найдена")
    if adj.status == AdjustmentStatus.POSTED:
        return adj
    if adj.target_type == TargetType.JOURNAL_ENTRY and adj.status == AdjustmentStatus.REQUESTED:
        # блокировки владельца (payment_request → budget) — до денежных счетов, канон §1.5
        target = JournalEntry.unscoped.filter(company_id=company_id, pk=adj.target_id).first()
        if target is not None:
            owner_hooks.run_before(company_id=company_id, actor_id=actor_id, adjustment=adj, entry=target)
    money_ids = _money_ids(company_id, adj)
    if money_ids:
        ledger_hooks.run_lock_hooks(company_id, money_ids)
    adj = _locked(company_id, adjustment_id)
    if adj.status == AdjustmentStatus.POSTED:
        return adj
    if adj.status != AdjustmentStatus.REQUESTED:
        raise InvalidState("Корректировка уже рассмотрена")
    if resolution is not None:
        if adj.target_type != TargetType.TRANSFER or resolution not in ("RETURN", "LOSS"):
            raise AdjustmentError("Недопустимое решение по расхождению")
        adj.corrected_data = {**adj.corrected_data, "resolution": resolution}
    adj.status = AdjustmentStatus.APPROVED
    adj.decided_by_id = actor_id
    adj.decided_at = timezone.now()
    adj.decision_comment = comment or ""
    adj.self_approved = adj.requested_by_id == actor_id
    adj.save()
    POSTERS[adj.target_type](adj, actor_id, money_ids)
    adj.status = AdjustmentStatus.POSTED
    adj.posted_at = timezone.now()
    adj.save()
    audit.record("adjustments.approved_and_posted", company_id=company_id, actor_id=actor_id,
                 object_type="adjustment", object_id=str(adj.pk),
                 data={"kind": adj.kind, "self_approved": adj.self_approved, "reason": adj.reason,
                       "reversal_entry_id": _s(adj.reversal_entry_id), "result_entry_id": _s(adj.result_entry_id)})
    return adj


@transaction.atomic
def reject_adjustment(*, company_id, actor_id, adjustment_id, reason) -> AdjustmentRequest:
    if not is_ceo():
        raise NotFound("Корректировка не найдена")
    if not reason or not reason.strip():
        raise AdjustmentError("Не указана причина отклонения")
    adj = _locked(company_id, adjustment_id)
    if adj.status == AdjustmentStatus.REJECTED:
        return adj
    if adj.status != AdjustmentStatus.REQUESTED:
        raise InvalidState("Корректировка уже рассмотрена")
    adj.status = AdjustmentStatus.REJECTED
    adj.decided_by_id = actor_id
    adj.decided_at = timezone.now()
    adj.decision_comment = reason.strip()
    adj.save()
    audit.record("adjustments.rejected", company_id=company_id, actor_id=actor_id, object_type="adjustment",
                 object_id=str(adj.pk), data={"reason": adj.decision_comment})
    return adj


def preview(adj: AdjustmentRequest) -> list[dict]:
    """Предпросмотр проводок «было / стало» для карточки. Суммы — строками."""
    if adj.target_type == TargetType.JOURNAL_ENTRY:
        flip = {"DEBIT": "CREDIT", "CREDIT": "DEBIT"}
        out = [{"operation_type": "REVERSAL",
                "lines": [{**ln, "side": flip[ln["side"]]} for ln in adj.original_data.get("lines", [])]}]
        if adj.kind == AdjustmentKind.CORRECTION:
            out.append({"operation_type": "CORRECTION", "lines": adj.corrected_data["lines"]})
        return out
    if adj.target_type == TargetType.CASH_RECONCILIATION:
        amount = adj.corrected_data["amount"]
        money, other = ("CREDIT", "DEBIT") if adj.kind == AdjustmentKind.CASH_SHORTAGE else ("DEBIT", "CREDIT")
        return [{"operation_type": adj.kind, "lines": [
            {"account": "6090", "side": other, "amount": amount},
            {"account": "money", "side": money, "amount": amount,
             "money_account_id": adj.original_data["money_account_id"]}]}]
    op = "TRANSFER_DISC_RETURN" if adj.corrected_data.get("resolution") == "RETURN" else "TRANSFER_DISC_LOSS"
    return [{"operation_type": op, "lines": [
        {"account": "source" if op == "TRANSFER_DISC_RETURN" else "6090", "side": "DEBIT",
         "amount": adj.original_data["difference"]},
        {"account": "1040", "side": "CREDIT", "amount": adj.original_data["difference"]}]}]


# ---------------------------------------------------------------- точки подключения главной книги

def validate_adjustment(company_id, adjustment_id, target_type=None, target_id=None) -> None:
    """Проводка по корректировке допустима, только пока корректировка утверждена и проводится (APPROVED)."""
    adj = AdjustmentRequest.unscoped.filter(company_id=company_id, pk=adjustment_id).first()
    if adj is None or adj.status != AdjustmentStatus.APPROVED:
        raise AdjustmentNotApproved("Корректировка не утверждена")
    if target_type is not None and (adj.target_type, adj.target_id) != (target_type, target_id):
        raise AdjustmentNotApproved("Корректировка относится к другому объекту")


def close_check(company_id, period_type, start_date, end_date) -> list[CloseIssue]:
    pending = AdjustmentRequest.unscoped.filter(
        company_id=company_id, status__in=[AdjustmentStatus.REQUESTED, AdjustmentStatus.APPROVED])
    count = pending.count()
    if not count:
        return []
    return [CloseIssue("adjustments_pending", "Есть нерассмотренные корректировки", count, True,
                       tuple(pending.values_list("pk", flat=True)[:50]))]
