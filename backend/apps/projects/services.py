"""Проекты, договоры, бюджеты и бюджетный контроль. Проводок не создаёт."""
import datetime as dt
import functools
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core.api_errors import DomainError
from apps.core.context import current_role, current_user_id
from apps.core.models import CompanySettings
from apps.core.numbering import next_number
from apps.core.timeutils import business_today
from apps.expenses.models import BudgetItem

from .models import (
    Budget,
    BudgetLine,
    BudgetOverrunApproval,
    BudgetStatus,
    Contract,
    ContractAmendment,
    ContractStage,
    Project,
    ProjectStatus,
)

ZERO = Decimal("0.00")


def _require_ceo():
    if current_role() != "CEO":
        raise DomainError("not_found", "Не найдено", status=404)  # закрытое неотличимо от несуществующего


def _existing(model, key):
    return model.objects.filter(idempotency_key=key).first() if key else None


def _create_once(model):
    """Идемпотентное создание: одновременный повтор с тем же ключом получает первую запись, а не ошибку БД
    (AUDIT_FINDINGS D-06). Тело выполняется в точке сохранения: при коллизии ключа побочные действия откатываются."""

    def decorator(fn):
        signature = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            key = signature.bind(*args, **kwargs).arguments.get("idempotency_key")
            try:
                with transaction.atomic():
                    return fn(*args, **kwargs)
            except (IntegrityError, DomainError):
                found = model.objects.filter(idempotency_key=key).first() if key else None
                if found is None:
                    raise
                return found, False

        return wrapper

    return decorator


# ---------- Проекты ----------

TRANSITIONS = {
    "activate": ({ProjectStatus.PLANNED}, ProjectStatus.ACTIVE),
    "suspend": ({ProjectStatus.ACTIVE}, ProjectStatus.SUSPENDED),
    "resume": ({ProjectStatus.SUSPENDED}, ProjectStatus.ACTIVE),
    "complete": ({ProjectStatus.ACTIVE}, ProjectStatus.COMPLETED),
    "cancel": ({ProjectStatus.PLANNED, ProjectStatus.ACTIVE, ProjectStatus.SUSPENDED}, ProjectStatus.CANCELLED),
}
REASON_REQUIRED = {"suspend", "cancel"}


@_create_once(Project)
def create_project(*, name, customer_id=None, description="", idempotency_key=None):
    _require_ceo()
    found = _existing(Project, idempotency_key)
    if found:
        return found, False
    year = business_today().year
    code = f"PRJ-{year}-{next_number('project', year):04d}"
    project = Project.objects.create(code=code, name=name, customer_id=customer_id, description=description,
                                     created_by_id=current_user_id(), idempotency_key=idempotency_key or None)
    audit.record("project.created", object_type="project", object_id=project.pk, data={"code": code, "name": name})
    return project, True


def update_project(project, data):
    _require_ceo()
    before = {k: str(getattr(project, k)) for k in data}
    for key, value in data.items():
        setattr(project, key, value)
    project.save()
    audit.record("project.updated", object_type="project", object_id=project.pk,
                 data={"before": before, "after": {k: str(getattr(project, k)) for k in before}})
    return project


def change_status(project_id, command, reason=""):
    _require_ceo()
    if command not in TRANSITIONS:
        raise DomainError("unknown_command", "Неизвестная команда", status=404)
    allowed_from, target = TRANSITIONS[command]
    with transaction.atomic():
        project = Project.objects.select_for_update().filter(pk=project_id).first()
        if project is None:
            raise DomainError("not_found", "Не найдено", status=404)
        if project.status == target and command != "resume":
            return project  # повтор команды: состояние уже достигнуто
        if project.status not in allowed_from:
            raise DomainError("invalid_transition", f"Переход {project.status} → {target} недопустим", status=409)
        if command in REASON_REQUIRED and not reason.strip():
            raise DomainError("reason_required", "Укажите причину", status=422)
        before = project.status
        project.status, project.status_reason = target, reason.strip()
        project.save(update_fields=["status", "status_reason"])
        audit.record(f"project.{command}", object_type="project", object_id=project.pk,
                     data={"from": before, "to": target, "reason": reason.strip()})
    return project


# ---------- Договоры ----------

# Модуль receivables зарегистрирует проверку «по договору есть операции» (поступления, приёмка работ).
_contract_operation_checks: list[Callable] = []


def register_contract_operations_check(fn: Callable) -> None:
    """fn(contract_id) -> bool. Если хотя бы одна проверка вернула True, договор не редактируется."""
    if fn not in _contract_operation_checks:
        _contract_operation_checks.append(fn)


def contract_has_operations(contract_id) -> bool:
    return any(check(contract_id) for check in _contract_operation_checks)


@_create_once(Contract)
def create_contract(project, data, idempotency_key=None):
    _require_ceo()
    found = _existing(Contract, idempotency_key)
    if found:
        return found, False
    try:
        with transaction.atomic():
            contract = Contract.objects.create(project=project, idempotency_key=idempotency_key or None, **data)
    except IntegrityError as exc:
        raise DomainError("number_already_exists", "Договор с таким номером уже есть в проекте", status=409) from exc
    audit.record("contract.created", object_type="contract", object_id=contract.pk,
                 data={"number": contract.number, "amount": str(contract.amount), "currency": contract.currency_id})
    return contract, True


def update_contract(contract, data):
    """Правка договора допустима только до первой операции; далее — допсоглашение."""
    _require_ceo()
    if contract.amendments.exists() or contract_has_operations(contract.pk):
        raise DomainError("contract_has_operations",
                          "По договору есть операции или допсоглашения: изменения оформляются допсоглашением",
                          status=409)
    before = {k: str(getattr(contract, k)) for k in data}
    for key, value in data.items():
        setattr(contract, key, value)
    contract.save()
    audit.record("contract.updated", object_type="contract", object_id=contract.pk,
                 data={"before": before, "after": {k: str(getattr(contract, k)) for k in before}})
    return contract


@_create_once(ContractAmendment)
def add_amendment(contract, data, idempotency_key=None):
    _require_ceo()
    found = _existing(ContractAmendment, idempotency_key)
    if found:
        return found, False
    try:
        with transaction.atomic():
            amendment = ContractAmendment.objects.create(contract=contract, created_by_id=current_user_id(),
                                                         idempotency_key=idempotency_key or None, **data)
    except IntegrityError as exc:
        raise DomainError("number_already_exists", "Допсоглашение с таким номером уже есть", status=409) from exc
    audit.record("contract.amended", object_type="contract", object_id=contract.pk,
                 data={"amendment": amendment.number, "new_amount": str(amendment.new_amount)})
    return amendment, True


def effective_contract_amount(contract) -> Decimal:
    last = contract.amendments.order_by("-created_at", "-id").first()
    return last.new_amount if last else contract.amount


def stage_due_date(stage, accepted_on: dt.date | None = None) -> dt.date | None:
    """Срок оплаты этапа. None — срок ещё не наступил как событие (нет даты подписания или приёмки)."""
    if stage.due_condition == "FIXED_DATE":
        return stage.due_date
    base = stage.contract.signed_on if stage.due_condition == "AFTER_SIGNING" else accepted_on
    if base is None:
        return None
    return base + dt.timedelta(days=stage.due_days or 0)


@_create_once(ContractStage)
def add_stage(contract, data, idempotency_key=None):
    _require_ceo()
    found = _existing(ContractStage, idempotency_key)
    if found:
        return found, False
    if data["due_condition"] == "FIXED_DATE" and not data.get("due_date"):
        raise DomainError("due_date_required", "Для фиксированной даты укажите due_date", status=422)
    if data["due_condition"] != "FIXED_DATE" and data.get("due_days") is None:
        raise DomainError("due_days_required", "Укажите число дней due_days", status=422)
    with transaction.atomic():
        Contract.objects.select_for_update().get(pk=contract.pk)
        total = sum((s.amount for s in contract.stages.all()), ZERO) + data["amount"]
        if total > effective_contract_amount(contract):
            raise DomainError("stages_exceed_contract", "Сумма этапов превышает стоимость договора", status=422)
        stage = ContractStage.objects.create(contract=contract, position=contract.stages.count() + 1,
                                             idempotency_key=idempotency_key or None, **data)
    audit.record("contract.stage_added", object_type="contract", object_id=contract.pk,
                 data={"stage": str(stage.pk), "amount": str(stage.amount)})
    return stage, True


# ---------- Бюджеты ----------

def _validate_lines(lines):
    seen = set()
    for line in lines:
        if line["budget_item"] not in BudgetItem.values:
            raise DomainError("unknown_budget_item", f"Неизвестная статья: {line['budget_item']}", status=422)
        if line["budget_item"] in seen:
            raise DomainError("duplicate_budget_item", "Статья бюджета указана дважды", status=422)
        if line["amount"] < 0:
            raise DomainError("negative_amount", "Сумма статьи не может быть отрицательной", status=422)
        seen.add(line["budget_item"])


@_create_once(Budget)
def create_budget(project, lines, warn_threshold_pct=None, idempotency_key=None):
    """Новая версия-черновик. Одновременно допускается один черновик на проект."""
    _require_ceo()
    found = _existing(Budget, idempotency_key)
    if found:
        return found, False
    _validate_lines(lines)
    with transaction.atomic():
        Project.objects.select_for_update().get(pk=project.pk)
        if Budget.objects.filter(project=project, status=BudgetStatus.DRAFT).exists():
            raise DomainError("draft_exists", "У проекта уже есть черновик бюджета", status=409)
        if warn_threshold_pct is None:
            settings = CompanySettings.objects.first()
            warn_threshold_pct = settings.budget_warn_threshold_pct if settings else 80
        version = (Budget.objects.filter(project=project).order_by("-version").values_list("version", flat=True)
                   .first() or 0) + 1
        budget = Budget.objects.create(project=project, version=version, warn_threshold_pct=warn_threshold_pct,
                                       idempotency_key=idempotency_key or None)
        for line in lines:
            BudgetLine.objects.create(budget=budget, **line)
    audit.record("budget.created", object_type="budget", object_id=budget.pk,
                 data={"project": str(project.pk), "version": version})
    return budget, True


def update_budget(budget, lines=None, warn_threshold_pct=None):
    _require_ceo()
    with transaction.atomic():
        budget = Budget.objects.select_for_update().get(pk=budget.pk)
        if budget.status != BudgetStatus.DRAFT:
            raise DomainError("budget_not_draft", "Изменять можно только черновик; создайте новую версию", status=409)
        if warn_threshold_pct is not None:
            budget.warn_threshold_pct = warn_threshold_pct
            budget.save(update_fields=["warn_threshold_pct"])
        if lines is not None:
            _validate_lines(lines)
            BudgetLine.objects.filter(budget=budget).delete()
            for line in lines:
                BudgetLine.objects.create(budget=budget, **line)
    audit.record("budget.updated", object_type="budget", object_id=budget.pk, data={"version": budget.version})
    return budget


def approve_budget(budget_id):
    """Утверждает черновик; прежняя утверждённая версия становится SUPERSEDED. Только CEO."""
    _require_ceo()
    with transaction.atomic():
        budget = Budget.objects.select_for_update().filter(pk=budget_id).first()
        if budget is None:
            raise DomainError("not_found", "Не найдено", status=404)
        if budget.status == BudgetStatus.APPROVED:
            return budget  # повтор команды
        if budget.status != BudgetStatus.DRAFT:
            raise DomainError("budget_not_draft", "Утвердить можно только черновик", status=409)
        if not budget.lines.exists():
            raise DomainError("budget_empty", "В бюджете нет статей", status=422)
        Budget.objects.filter(project_id=budget.project_id, status=BudgetStatus.APPROVED).update(
            status=BudgetStatus.SUPERSEDED)
        budget.status = BudgetStatus.APPROVED
        budget.approved_by_id = current_user_id()
        budget.approved_at = timezone.now()
        budget.save(update_fields=["status", "approved_by", "approved_at"])
        audit.record("budget.approved", object_type="budget", object_id=budget.pk,
                     data={"project": str(budget.project_id), "version": budget.version,
                           "total": str(sum((line.amount for line in budget.lines.all()), ZERO))})
    return budget


# ---------- Бюджетный контроль ----------

def _zero_provider(project_id, budget_item, exclude_request_id=None) -> Decimal:
    return ZERO


# Провайдер занятости бюджета. Модуль requests зарегистрирует расчёт по решению директора №28:
# по каждой заявке max(утверждено, оплачено, признано) с учётом возвратов и сторно.
_occupancy_provider: Callable = _zero_provider


_base_provider: Callable = _zero_provider


def register_occupancy_provider(fn: Callable, permanent: bool = False) -> None:
    """fn(project_id, budget_item, exclude_request_id=None) -> Decimal (TJS).
    permanent=True — провайдер приложения (модуль заявок): к нему возвращает reset_occupancy_provider."""
    global _occupancy_provider, _base_provider
    _occupancy_provider = fn
    if permanent:
        _base_provider = fn


_extra_providers: list[Callable] = []


def register_extra_occupancy_provider(fn: Callable) -> None:
    """Дополнительный источник занятости статьи (та же сигнатура): начисленная зарплата по статье LABOR.
    Суммируется с основным провайдером; подмена основного в тестах его не отключает."""
    if fn not in _extra_providers:
        _extra_providers.append(fn)


def reset_occupancy_provider() -> None:
    global _occupancy_provider
    _occupancy_provider = _base_provider


def occupancy(project_id, budget_item, exclude_request_id=None) -> Decimal:
    """Занятость статьи (FINANCIAL_MODEL п. 7.3): заявки (основной провайдер) + расходы без заявки (доп. провайдеры).
    Единая функция для проверки лимита и для карточки проекта — числа совпадают по построению."""
    occupied = Decimal(_occupancy_provider(project_id, budget_item, exclude_request_id))
    return occupied + sum((Decimal(fn(project_id, budget_item, exclude_request_id)) for fn in _extra_providers),
                          ZERO)


def extra_occupancy(project_id, budget_item) -> Decimal:
    """Признанные расходы без заявки по статье (п. 7.3, шаг 8: производственная зарплата LABOR)."""
    return sum((Decimal(fn(project_id, budget_item, None)) for fn in _extra_providers), ZERO)


def budget_state(total, limit, threshold) -> str:
    if total > limit:
        return "EXCEEDED"
    if limit > 0 and total * 100 >= limit * threshold:
        return "WARN"
    return "OK"


# Показатели заявок проекта по статьям (модуль requests регистрирует при запуске; projects от requests не зависит).
def _no_finance_rows(company_id, project_id) -> dict:
    return {}


_finance_rows_provider: Callable = _no_finance_rows


def register_finance_rows_provider(fn: Callable) -> None:
    global _finance_rows_provider
    _finance_rows_provider = fn


FINANCE_KEYS = ("approved", "paid", "expense_recognized", "documents_pending_verification",
                "paid_without_verified_documents", "recognized_unpaid", "reserved")


def project_finance(project) -> dict:
    """Карточка проекта T1 (канон §9.5, D-39): бюджет, расходы и резервы по статьям. Только чтение, без блокировок.
    Себестоимость, результат и рентабельность — T2 (API_SPECIFICATION §11)."""
    _require_ceo()
    budget = Budget.objects.filter(project_id=project.pk, status=BudgetStatus.APPROVED).first()
    limits = {ln.budget_item: ln.amount for ln in budget.lines.all()} if budget else {}
    threshold = budget.warn_threshold_pct if budget else 100
    rows = _finance_rows_provider(project.company_id, project.pk)
    items, total = [], {k: ZERO for k in (*FINANCE_KEYS, "limit", "occupied", "without_request")}
    for item in BudgetItem.values:
        r = rows.get(item)
        extra = extra_occupancy(project.pk, item)
        if item not in limits and r is None and extra == 0:
            continue
        limit = limits.get(item, ZERO)
        occupied = occupancy(project.pk, item)
        vals = {k: (r[k] if r else ZERO) for k in FINANCE_KEYS}
        row = {"budget_item": item, "has_budget_line": item in limits, "limit": limit, "occupied": occupied,
               "available": limit - occupied, "overrun": max(occupied - limit, ZERO),
               "state": budget_state(occupied, limit, threshold), **vals,
               "recognized_without_request": extra,
               "requests_count": r["requests_count"] if r else 0,
               "breakdown": {"expense_recognized": (r["breakdown_recognized"] if r else ZERO) + extra,
                             "paid_without_verified_documents": r["breakdown_paid_ahead"] if r else ZERO,
                             "approved_not_executed": r["breakdown_approved_unexecuted"] if r else ZERO}}
        items.append(row)
        for k in FINANCE_KEYS:
            total[k] += vals[k]
        total["limit"] += limit
        total["occupied"] += occupied
        total["without_request"] += extra
    totals = {"limit": total["limit"], "occupied": total["occupied"], "available": total["limit"] - total["occupied"],
              **{k: total[k] for k in FINANCE_KEYS}, "recognized_without_request": total["without_request"]}
    return {"project_id": project.pk, "currency": "TJS", "budget_id": budget.pk if budget else None,
            "budget_version": budget.version if budget else None, "warn_threshold_pct": budget.warn_threshold_pct
            if budget else None, "items": items, "totals": totals}


@dataclass(frozen=True)
class BudgetCheck:
    has_budget: bool
    limit: Decimal
    occupied: Decimal
    available: Decimal       # limit − occupied (может быть отрицательным)
    requested: Decimal
    overrun: Decimal         # на сколько occupied + requested превышает limit (0, если не превышает)
    warn_threshold_pct: int
    state: str               # OK | WARN | EXCEEDED


def check_budget(project_id, budget_item, amount_base, exclude_request_id=None) -> BudgetCheck:
    """Проверка лимита статьи бюджета для суммы amount_base (TJS).

    Вызывается внутри транзакции утверждения заявки ПОСЛЕ блокировки payment_request и ДО блокировки
    money_account (канон §1.5): строка бюджета блокируется FOR UPDATE, поэтому два одновременных
    утверждения по одной статье не могут оба пройти проверку на старых данных.
    Проект без утверждённого бюджета или без статьи: лимит 0 — любая сумма даёт EXCEEDED (строгий вариант).
    """
    if budget_item not in BudgetItem.values:
        raise DomainError("unknown_budget_item", f"Неизвестная статья: {budget_item}", status=422)
    amount_base = Decimal(amount_base)
    if amount_base < 0:
        raise DomainError("negative_amount", "Сумма не может быть отрицательной", status=422)
    with transaction.atomic():
        budget = Budget.objects.filter(project_id=project_id, status=BudgetStatus.APPROVED).first()
        line = None
        if budget is not None:
            line = BudgetLine.objects.select_for_update().filter(budget=budget, budget_item=budget_item).first()
        if line is None:
            # Статьи (или бюджета) нет — блокировать нечего, а параллельные утверждения обязаны идти по очереди:
            # на уровне «budget» канона блокируется сам бюджет, а без него — проект.
            if budget is not None:
                Budget.objects.select_for_update().filter(pk=budget.pk).first()
            else:
                Project.objects.select_for_update().filter(pk=project_id).first()
        limit = line.amount if line else ZERO
        threshold = budget.warn_threshold_pct if budget else 100
        occupied = occupancy(project_id, budget_item, exclude_request_id)
        total = occupied + amount_base
        overrun = max(total - limit, ZERO)
        state = budget_state(total, limit, threshold)
        return BudgetCheck(has_budget=line is not None, limit=limit, occupied=occupied, available=limit - occupied,
                           requested=amount_base, overrun=overrun, warn_threshold_pct=threshold, state=state)


@_create_once(BudgetOverrunApproval)
def approve_overrun(*, project_id, budget_item, amount, reason, payment_request_id=None, idempotency_key=None):
    """Разрешение CEO на превышение бюджета. Причина обязательна, запись неизменяема и идёт в аудит."""
    _require_ceo()
    found = _existing(BudgetOverrunApproval, idempotency_key)
    if found:
        return found, False
    if not (reason or "").strip():
        raise DomainError("reason_required", "Укажите причину превышения", status=422)
    if budget_item not in BudgetItem.values:
        raise DomainError("unknown_budget_item", f"Неизвестная статья: {budget_item}", status=422)
    if Decimal(amount) <= 0:
        raise DomainError("invalid_amount", "Сумма превышения должна быть больше нуля", status=422)
    if not Project.objects.filter(pk=project_id).exists():
        raise DomainError("not_found", "Не найдено", status=404)
    approval = BudgetOverrunApproval.objects.create(
        project_id=project_id, budget_item=budget_item, amount=amount, reason=reason.strip(),
        payment_request_id=payment_request_id, approved_by_id=current_user_id(),
        idempotency_key=idempotency_key or None)
    audit.record("budget.overrun_approved", object_type="project", object_id=project_id,
                 data={"budget_item": budget_item, "amount": str(amount), "reason": reason.strip(),
                       "payment_request_id": str(payment_request_id or "")})
    return approval, True


def approved_overrun_amount(project_id, budget_item, payment_request_id) -> Decimal:
    """Сумма разрешённого CEO превышения под конкретную заявку."""
    rows = BudgetOverrunApproval.objects.filter(project_id=project_id, budget_item=budget_item,
                                                payment_request_id=payment_request_id)
    return sum((r.amount for r in rows), ZERO)


def ensure_within_budget(project_id, budget_item, amount_base, payment_request_id=None) -> BudgetCheck:
    """Для утверждения заявки: пропускает OK/WARN; EXCEEDED — только при разрешении CEO на всю сумму превышения."""
    check = check_budget(project_id, budget_item, amount_base, exclude_request_id=payment_request_id)
    if check.state == "EXCEEDED":
        allowed = approved_overrun_amount(project_id, budget_item, payment_request_id) if payment_request_id else ZERO
        if allowed < check.overrun:
            raise DomainError("budget_exceeded", "Превышение бюджета требует разрешения генерального директора",
                              status=409, details={"budget_item": budget_item, "overrun": str(check.overrun)})
    return check
