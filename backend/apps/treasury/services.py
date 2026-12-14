"""Казначейство: денежные счета, передачи через 1040, оплаты, резервы по фонду валюты, обмен, сверка.

Контракт — docs/LEDGER_IMPLEMENTATION_NOTES.md §3. Порядок блокировок: money_account (по id) → reservation → прочие.
Права проверяются здесь (сервер), а не только в API. Роль берётся из контекста запроса.
"""
import dataclasses
import datetime as dt
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.audit import services as audit
from apps.core.context import current_role
from apps.core.models import FxRate
from apps.core.numbering import next_number
from apps.ledger import hooks as ledger_hooks
from apps.ledger import services as ledger
from apps.ledger.exceptions import IdempotencyConflict, InvalidLine
from apps.ledger.models import EntryLine, JournalEntry
from apps.ledger.services import CONFIDENTIAL_NUMBER_BASE, Line, business_today, money

from . import hooks as treasury_hooks
from .balances import carrying_base, lock_accounts
from .exceptions import (
    AlreadyReconciled,
    DirectionNotAllowed,
    Forbidden,
    FxRateRequired,
    InstantNotAllowed,
    InsufficientFreeFunds,
    InvalidState,
    NotFound,
    TreasuryError,
)
from .models import (
    CONFIDENTIAL_KINDS,
    FUND_KINDS,
    LEDGER_CODE,
    AccountKind,
    CashReconciliation,
    FundingMode,
    FxExchange,
    MoneyAccount,
    MoneyAccountBalance,
    ReconciliationNote,
    ReconciliationStatus,
    Reservation,
    ReservationEvent,
    ReservationStatus,
    Transfer,
    TransferHiddenSide,
    TransferKind,
    TransferStatus,
)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
BASE = "TJS"
K = AccountKind

# Допустимые направления передач через 1040 (docs/API_SPECIFICATION.md §7.2)
DIRECTIONS = {
    (K.CEO_ON_HAND, K.OFFICE_CASH), (K.HOME_CASH, K.OFFICE_CASH), (K.CEO_ON_HAND, K.BANK), (K.HOME_CASH, K.BANK),
    (K.OFFICE_CASH, K.HOME_CASH), (K.OFFICE_CASH, K.CEO_ON_HAND), (K.OFFICE_CASH, K.BANK),
    (K.BANK, K.CEO_ON_HAND), (K.BANK, K.HOME_CASH), (K.BANK, K.OFFICE_CASH), (K.BANK, K.BANK),
    (K.OFFICE_CASH, K.ACCOUNTABLE), (K.ACCOUNTABLE, K.OFFICE_CASH),
}
INSTANT_KINDS = {K.CEO_ON_HAND, K.HOME_CASH, K.BANK}
SEND_OP = {TransferKind.REGULAR: "TRANSFER_SEND", TransferKind.ADVANCE_ISSUE: "ADV_ISSUE_SEND",
           TransferKind.ADVANCE_RETURN: "ADV_RETURN_SEND"}
RECEIVE_OP = {TransferKind.REGULAR: "TRANSFER_RECEIVE", TransferKind.ADVANCE_ISSUE: "ADV_ISSUE_RECEIVE",
              TransferKind.ADVANCE_RETURN: "ADV_RETURN_RECEIVE"}
PAY_OP_KIND = {"PAY_CASHIER": K.OFFICE_CASH, "PAY_ACCOUNTABLE": K.ACCOUNTABLE, "PAY_BANK": K.BANK,
               "PAY_HOME": K.HOME_CASH, "PAY_CEO": K.CEO_ON_HAND}


def _is_ceo() -> bool:
    return current_role() == "CEO"


def _require_ceo():
    if not _is_ceo():
        raise Forbidden("Действие доступно только генеральному директору")


def _posted_before(company_id, idempotency_key) -> bool:
    """Повтор команды с тем же ключом: проводка уже есть, второе событие аудита не пишется."""
    return JournalEntry.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key).exists()


def _audit_entry(action, company_id, actor_id, entry, **data):
    """Событие команды в хеш-цепочке аудита — после post_entry (единый порядок блокировок с журналом)."""
    audit.record(action, company_id=company_id, actor_id=actor_id, object_type="journal_entry",
                 object_id=str(entry.pk), data={"operation_type": entry.operation_type, **data})


def _audit_reservation(action, r, actor_id, delta, reason):
    audit.record(action, company_id=r.company_id, actor_id=actor_id, object_type="reservation", object_id=str(r.pk),
                 data={"payment_request_id": str(r.payment_request_id), "currency": r.currency,
                       "delta": str(delta), "amount": str(r.amount), "funding_mode": r.funding_mode,
                       "reason": reason})


def _positive(amount) -> Decimal:
    value = money(amount)
    if value != Decimal(str(amount)):
        raise InvalidLine("Сумма содержит более двух знаков после запятой")
    if value <= 0:
        raise InvalidLine("Сумма должна быть положительной")
    return value


def _account(company_id, account_id, *, for_update=False) -> MoneyAccount:
    """Счёт, видимый в текущем контексте. Конфиденциальный для не-CEO не существует."""
    qs = MoneyAccount.unscoped.filter(company_id=company_id, pk=account_id)
    if not _is_ceo():
        qs = qs.filter(is_confidential=False)
    acc = qs.first()
    if acc is None:
        raise NotFound("Счёт не найден")
    return acc


def _balance_row(account) -> MoneyAccountBalance:
    return MoneyAccountBalance.unscoped.get(money_account_id=account.pk)


def _money_line(acc: MoneyAccount, side, amount, base, payment_request_id=None) -> Line:
    return Line(
        account=acc.ledger_code, side=side, amount=amount, currency=acc.currency, amount_base=base,
        fx_rate_source=None if acc.currency == BASE else "CARRYING", money_account_id=acc.pk,
        employee_id=acc.employee_id if acc.kind == K.ACCOUNTABLE else None, payment_request_id=payment_request_id,
    )


def _ceo_user(company_id):
    user = get_user_model().objects.filter(company_id=company_id, role="CEO", is_active=True).order_by("pk").first()
    if user is None:
        raise TreasuryError("В компании нет активного генерального директора")
    return user


def get_rate(company_id, currency: str, on_date: dt.date) -> Decimal | None:
    """Последний известный курс на дату (история не изменяется). Для TJS — 1."""
    if currency == BASE:
        return Decimal("1")
    row = (FxRate.unscoped.filter(company_id=company_id, currency_id=currency, rate_date__lte=on_date)
           .order_by("-rate_date", "-created_at").first())
    return row.rate if row else None


# ---------------------------------------------------------------- счета

@transaction.atomic
def create_money_account(*, company_id, actor_id, kind, name, currency, responsible_user_id=None,
                         employee_id=None) -> MoneyAccount:
    """Создание счёта — только CEO. Счёт TRANSIT создаётся только сервером (get_transit_account)."""
    _require_ceo()
    if kind not in K.values or kind == K.TRANSIT:
        raise TreasuryError("Недопустимый вид счёта")
    return _create_account(company_id, actor_id, kind, name, currency, responsible_user_id, employee_id)


def _create_account(company_id, actor_id, kind, name, currency, responsible_user_id, employee_id):
    currency = currency.upper()
    confidential = kind in CONFIDENTIAL_KINDS
    if confidential:
        responsible_user_id = _ceo_user(company_id).pk  # операции домашней кассы и 1005 выполняет только директор
    if kind == K.ACCOUNTABLE:
        if responsible_user_id is None:
            raise TreasuryError("Для подотчётного счёта нужен сотрудник")
        employee_id = employee_id or responsible_user_id
    if responsible_user_id is not None and not get_user_model().objects.filter(
            pk=responsible_user_id, company_id=company_id).exists():
        raise NotFound("Пользователь не найден")
    try:
        with transaction.atomic():
            acc = MoneyAccount.unscoped.create(
                company_id=company_id, kind=kind, name=name, currency=currency, ledger_code=LEDGER_CODE[kind],
                responsible_user_id=responsible_user_id, employee_id=employee_id, is_confidential=confidential)
            MoneyAccountBalance.unscoped.create(company_id=company_id, money_account=acc,
                                                is_confidential=confidential)
    except IntegrityError as exc:
        raise InvalidState("Такой счёт уже существует") from exc
    audit.record("treasury.account_created", company_id=company_id, actor_id=actor_id, object_type="money_account",
                 object_id=str(acc.pk), data={"kind": kind, "currency": currency})
    return acc


@transaction.atomic
def update_money_account(*, company_id, actor_id, money_account_id, name=None,
                         responsible_user_id=None) -> MoneyAccount:
    """Изменение названия и ответственного — только CEO. Вид, валюта и счёт плана не меняются."""
    _require_ceo()
    acc = lock_accounts(company_id, [_account(company_id, money_account_id).pk])[money_account_id]
    if acc.kind == K.TRANSIT:
        raise NotFound("Счёт не найден")
    changes = {}
    if name is not None and name.strip() and name.strip() != acc.name:
        changes["name"] = [acc.name, name.strip()]
        acc.name = name.strip()
    if responsible_user_id is not None and responsible_user_id != acc.responsible_user_id:
        if acc.kind in CONFIDENTIAL_KINDS or acc.kind == K.ACCOUNTABLE:
            raise TreasuryError("Ответственный этого счёта не изменяется")
        if not get_user_model().objects.filter(pk=responsible_user_id, company_id=company_id,
                                               is_active=True).exists():
            raise NotFound("Пользователь не найден")
        changes["responsible_user_id"] = [str(acc.responsible_user_id or ""), str(responsible_user_id)]
        acc.responsible_user_id = responsible_user_id
    if changes:
        acc.save(update_fields=["name", "responsible_user"])
        audit.record("treasury.account_updated", company_id=company_id, actor_id=actor_id,
                     object_type="money_account", object_id=str(acc.pk), data=changes)
    return acc


@transaction.atomic
def set_account_active(*, company_id, actor_id, money_account_id, active: bool) -> MoneyAccount:
    """Деактивация — только CEO, при нулевом остатке и без незавершённых передач. Счёт не удаляется."""
    _require_ceo()
    acc = lock_accounts(company_id, [_account(company_id, money_account_id).pk])[money_account_id]
    if acc.kind == K.TRANSIT:
        raise NotFound("Счёт не найден")
    if acc.is_active == active:
        return acc
    if not active:
        if _balance_row(acc).balance != 0:
            raise InvalidState("Нельзя деактивировать счёт с ненулевым остатком")
        hidden_ids = TransferHiddenSide.unscoped.filter(company_id=company_id).filter(
            Q(from_account=acc) | Q(to_account=acc)).values("transfer_id")
        busy = Transfer.unscoped.filter(company_id=company_id).filter(
            Q(from_account=acc) | Q(to_account=acc) | Q(pk__in=hidden_ids)).filter(
            Q(status__in=[TransferStatus.CREATED, TransferStatus.SENT, TransferStatus.AWAITING_CONFIRMATION])
            | Q(status=TransferStatus.DISCREPANCY, discrepancy_resolution=""))
        if busy.exists():
            raise InvalidState("По счёту есть незавершённые передачи")
    acc.is_active = active
    acc.save(update_fields=["is_active"])
    audit.record("treasury.account_activated" if active else "treasury.account_deactivated", company_id=company_id,
                 actor_id=actor_id, object_type="money_account", object_id=str(acc.pk))
    return acc


def get_transit_account(company_id, currency) -> MoneyAccount:
    """Системный счёт «Деньги в пути» (1040) по валюте; создаётся при первом обращении."""
    acc = MoneyAccount.unscoped.filter(company_id=company_id, kind=K.TRANSIT, currency=currency).first()
    if acc is not None:
        return acc
    try:
        with transaction.atomic():
            acc = MoneyAccount.unscoped.create(company_id=company_id, kind=K.TRANSIT, currency=currency,
                                               name=f"Деньги в пути ({currency})", ledger_code="1040")
            MoneyAccountBalance.unscoped.create(company_id=company_id, money_account=acc)
            return acc
    except IntegrityError:
        return MoneyAccount.unscoped.get(company_id=company_id, kind=K.TRANSIT, currency=currency)


@transaction.atomic
def ensure_accountable_account(*, company_id, user_id, currency, employee_id=None) -> MoneyAccount:
    """Подотчётный счёт сотрудника (1100) по валюте — создаётся системой при первой выдаче."""
    acc = MoneyAccount.unscoped.filter(company_id=company_id, kind=K.ACCOUNTABLE, currency=currency.upper(),
                                       employee_id=employee_id or user_id).first()
    if acc is not None:
        return acc
    user = get_user_model().objects.filter(pk=user_id, company_id=company_id).first()
    if user is None:
        raise NotFound("Пользователь не найден")
    return _create_account(company_id, user_id, K.ACCOUNTABLE, f"Подотчёт: {user.full_name or user.email}", currency,
                           user_id, employee_id)


@transaction.atomic
def set_opening_balance(*, company_id, actor_id, money_account_id, amount, entry_date, idempotency_key,
                        fx_rate=None):
    """Временный начальный остаток счёта: Дт счёт / Кт 3090 (OPENING_PROVISIONAL). Только CEO."""
    _require_ceo()
    acc = _account(company_id, money_account_id)
    if acc.kind == K.TRANSIT:
        raise TreasuryError("Начальный остаток транзитного счёта не вводится")
    amount = _positive(amount)
    if acc.currency == BASE:
        base = amount
    else:
        rate = Decimal(str(fx_rate)) if fx_rate is not None else get_rate(company_id, acc.currency, entry_date)
        if rate is None:
            raise FxRateRequired("Не задан курс валюты на дату остатка")
        base = (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    lock_accounts(company_id, [acc.pk])
    replay = _posted_before(company_id, idempotency_key)
    entry = ledger.post_opening_provisional(
        company_id=company_id, actor_id=actor_id, entry_date=entry_date, idempotency_key=idempotency_key,
        scope_id=acc.pk,
        lines=[_money_line(acc, "DEBIT", amount, base), Line("3090", "CREDIT", base)],
    )
    if not replay:
        _audit_entry("treasury.opening_balance_set", company_id, actor_id, entry, money_account_id=str(acc.pk))
    return entry


# ---------------------------------------------------------------- передачи

def _transfer(company_id, transfer_id, *, for_update=False) -> Transfer:
    qs = Transfer.unscoped.filter(company_id=company_id, pk=transfer_id)
    if for_update:
        qs = qs.select_for_update()
    t = qs.first()
    if t is None:
        raise NotFound("Передача не найдена")
    return t


def _visible_transfer(company_id, actor_id, transfer_id) -> Transfer:
    t = _transfer(company_id, transfer_id)
    if not _is_ceo() and (t.is_confidential or actor_id not in (t.sender_id, t.receiver_id, t.created_by_id)):
        raise NotFound("Передача не найдена")
    return t


@transaction.atomic
def create_transfer(*, company_id, actor_id, from_account_id, to_account_id=None, amount, purpose, idempotency_key,
                    payment_request_id=None, kind="REGULAR", comment="", to_ceo=False) -> Transfer:
    """Создаёт передачу в статусе CREATED (проводок нет).

    `to_ceo=True` без `to_account_id` — передача директору от сотрудника, который не видит его счетов:
    счёт зачисления (домашняя касса или 1005) директор выбирает при подтверждении.
    """
    if not idempotency_key:
        raise TreasuryError("Не задан ключ идемпотентности")
    amount = _positive(amount)
    existing = Transfer.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key).first()
    if existing is not None:
        same = (existing.source_account_id == from_account_id and existing.amount == amount
                and existing.kind == kind and existing.created_by_id == actor_id
                and (to_account_id is None or existing.target_account_id == to_account_id))
        if not same:
            raise IdempotencyConflict("Ключ идемпотентности уже использован с другим содержимым")
        return existing
    if kind not in (TransferKind.REGULAR, TransferKind.ADVANCE_ISSUE, TransferKind.ADVANCE_RETURN):
        raise TreasuryError("Недопустимый вид передачи")
    if not purpose or not purpose.strip():
        raise TreasuryError("Не указано назначение передачи")
    src = _account(company_id, from_account_id)
    if to_account_id is not None:
        dst = _account(company_id, to_account_id)
        to_ceo = dst.is_confidential
    elif to_ceo:
        dst = None
    else:
        raise TreasuryError("Не указан счёт-получатель")
    if dst is not None and dst.pk == src.pk:
        raise DirectionNotAllowed("Отправитель и получатель совпадают")
    if not src.is_active or (dst is not None and not dst.is_active):
        raise InvalidState("Счёт деактивирован")
    if dst is not None and dst.currency != src.currency:
        raise DirectionNotAllowed("Передача возможна только в одной валюте; для смены валюты — обмен")
    if dst is None:
        if src.kind not in (K.OFFICE_CASH, K.BANK):
            raise DirectionNotAllowed("Недопустимое направление передачи")
    elif (src.kind, dst.kind) not in DIRECTIONS:
        raise DirectionNotAllowed("Недопустимое направление передачи")
    expected_kind = TransferKind.REGULAR
    if dst is not None and dst.kind == K.ACCOUNTABLE:
        expected_kind = TransferKind.ADVANCE_ISSUE
    elif src.kind == K.ACCOUNTABLE:
        expected_kind = TransferKind.ADVANCE_RETURN
    if kind != expected_kind:
        raise DirectionNotAllowed("Вид передачи не соответствует направлению")
    if kind == TransferKind.ADVANCE_ISSUE and payment_request_id is None:
        raise TreasuryError("Выдача под отчёт возможна только по утверждённой заявке")
    if src.responsible_user_id is None or (dst is not None and dst.responsible_user_id is None):
        raise InvalidState("У счёта не назначен ответственный")
    receiver_id = dst.responsible_user_id if dst is not None else _ceo_user(company_id).pk
    allowed = {src.responsible_user_id}
    if kind == TransferKind.ADVANCE_ISSUE:
        allowed.add(receiver_id)  # сотрудник запрашивает выдачу по своей заявке
    if not _is_ceo() and actor_id not in allowed:
        # Чужой счёт-источник для роли не существует — тот же ответ, что и у чтения счёта (D-11).
        raise NotFound("Счёт не найден")
    hidden = bool(src.is_confidential and dst is not None and dst.is_confidential)
    number = (CONFIDENTIAL_NUMBER_BASE + next_number("transfer_confidential", 0, company_id) if hidden
              else next_number("transfer", 0, company_id))  # отдельный ряд номеров скрытых передач (D-10)
    t = Transfer(
        company_id=company_id, number=number, kind=kind, to_ceo=to_ceo,
        to_confidential=bool(to_ceo if dst is None else dst.is_confidential), currency=src.currency, amount=amount,
        purpose=purpose.strip(), comment=comment, sender_id=src.responsible_user_id, receiver_id=receiver_id,
        created_by_id=actor_id, payment_request_id=payment_request_id, idempotency_key=idempotency_key,
        is_confidential=hidden,
    )
    t.set_sides(src, dst)
    t.save(force_insert=True)
    t.save_hidden_side()
    audit.record("treasury.transfer_created", company_id=company_id, actor_id=actor_id, object_type="transfer",
                 object_id=str(t.pk), data={"number": t.number, "kind": kind})
    return t


@transaction.atomic
def send_transfer(*, company_id, actor_id, transfer_id, idempotency_key) -> Transfer:
    """Отправитель подтверждает выдачу: Дт 1040 / Кт источник; CREATED → SENT → AWAITING_CONFIRMATION."""
    t = _visible_transfer(company_id, actor_id, transfer_id)
    if actor_id != t.sender_id:
        raise Forbidden("Отправку подтверждает только отправитель")
    transit = get_transit_account(company_id, t.currency)
    src_id = t.source_account_id
    accounts = lock_accounts(company_id, [src_id, transit.pk])
    t = _transfer(company_id, transfer_id, for_update=True)
    if t.status != TransferStatus.CREATED:
        if t.send_key and t.send_key == idempotency_key:
            return t
        raise InvalidState("Передача уже отправлена или отменена")
    src = accounts[src_id]
    base = carrying_base(src, _balance_row(src), t.amount)
    entry = ledger.post_entry(
        company_id=company_id, actor_id=actor_id, operation_type=SEND_OP[t.kind], entry_date=business_today(),
        idempotency_key=f"transfer:{t.pk}:send", source_type="transfer", source_id=t.pk,
        description=f"Передача №{t.number}: отправлено",
        lines=[_money_line(transit, "DEBIT", t.amount, base, t.payment_request_id),
               _money_line(src, "CREDIT", t.amount, base, t.payment_request_id)],
    )
    if t.kind == TransferKind.ADVANCE_ISSUE:
        # Деньги покидают фонд компании — резерв заявки уменьшается в момент выдачи (ACCOUNTING_RULES §3).
        # После проводки: единый порядок «счета → журнал аудита → резерв», как у прямой оплаты заявки.
        consume_reservation(company_id=company_id, actor_id=actor_id, payment_request_id=t.payment_request_id,
                            amount=t.amount, reason=f"Выдача под отчёт, передача №{t.number}", entry_id=entry.pk)
    t.amount_base, t.send_entry, t.send_key = base, entry, idempotency_key
    t.sent_at = timezone.now()
    t.status = TransferStatus.AWAITING_CONFIRMATION
    t.save(update_fields=["amount_base", "send_entry", "send_key", "sent_at", "status"])
    audit.record("treasury.transfer_sent", company_id=company_id, actor_id=actor_id, object_type="transfer",
                 object_id=str(t.pk), data={"transitions": ["SENT", "AWAITING_CONFIRMATION"]})
    treasury_hooks.notify_transfer(treasury_hooks.SENT, t)
    return t


@transaction.atomic
def confirm_transfer(*, company_id, actor_id, transfer_id, received_amount, idempotency_key,
                     to_account_id=None) -> Transfer:
    """Получатель подтверждает фактически полученную сумму: Дт получатель / Кт 1040.

    Меньше отправленного → проводится только полученное, статус DISCREPANCY, разница остаётся на 1040
    до решения директора (resolve_discrepancy). Автоматического исправления нет.
    """
    t = _visible_transfer(company_id, actor_id, transfer_id)
    if actor_id != t.receiver_id:
        raise Forbidden("Получение подтверждает только получатель")
    received = money(received_amount)
    if received != Decimal(str(received_amount)) or received < 0:
        raise InvalidLine("Недопустимая полученная сумма")
    dst_id = t.target_account_id
    if dst_id is None:
        if to_account_id is None:
            raise TreasuryError("Укажите счёт зачисления")
        dst = _account(company_id, to_account_id)
        if dst.kind not in CONFIDENTIAL_KINDS or dst.currency != t.currency or not dst.is_active:
            raise DirectionNotAllowed("Счёт зачисления — домашняя касса или деньги у директора в валюте передачи")
        dst_id = dst.pk
    elif to_account_id is not None and to_account_id != dst_id:
        raise TreasuryError("Счёт-получатель передачи уже определён")
    transit = get_transit_account(company_id, t.currency)
    accounts = lock_accounts(company_id, [dst_id, transit.pk])
    t = _transfer(company_id, transfer_id, for_update=True)
    if t.status != TransferStatus.AWAITING_CONFIRMATION:
        if t.confirm_key and t.confirm_key == idempotency_key:
            return t
        raise InvalidState("Передача не ожидает подтверждения")
    if received > t.amount:
        raise TreasuryError("Получено больше отправленного: излишек оформляется корректировкой директора")
    dst = accounts[dst_id]
    full = received == t.amount
    base = t.amount_base if full else (t.amount_base * received / t.amount).quantize(CENT, rounding=ROUND_HALF_UP)
    entry = None
    if received > 0:
        op = RECEIVE_OP[t.kind] if full or t.kind != TransferKind.REGULAR else "TRANSFER_RECEIVE_PART"
        entry = ledger.post_entry(
            company_id=company_id, actor_id=actor_id, operation_type=op, entry_date=business_today(),
            idempotency_key=f"transfer:{t.pk}:receive", source_type="transfer", source_id=t.pk,
            description=f"Передача №{t.number}: получено",
            lines=[_money_line(dst, "DEBIT", received, base, t.payment_request_id),
                   _money_line(transit, "CREDIT", received, base, t.payment_request_id)],
        )
    if t.kind == TransferKind.ADVANCE_RETURN and received > 0:
        restore_reservation(company_id=company_id, actor_id=actor_id, payment_request_id=t.payment_request_id,
                            amount=received, reason=f"Возврат в кассу, передача №{t.number}")
    t.to_account, t.to_confidential = (None if dst.is_confidential else dst), dst.is_confidential
    t._pending_hidden = (None, dst.pk if dst.is_confidential else None)
    t.received_amount, t.receive_entry, t.confirm_key = received, entry, idempotency_key
    t.confirmed_at = timezone.now()
    t.status = TransferStatus.RECEIVED if full else TransferStatus.DISCREPANCY
    t.save(update_fields=["to_account", "to_confidential", "received_amount", "receive_entry", "confirm_key",
                          "confirmed_at", "status"])
    t.save_hidden_side()
    audit.record("treasury.transfer_received" if full else "treasury.transfer_discrepancy", company_id=company_id,
                 actor_id=actor_id, object_type="transfer", object_id=str(t.pk), data={"status": t.status})
    treasury_hooks.notify_transfer(treasury_hooks.RECEIVED if full else treasury_hooks.DISCREPANCY, t)
    return t


@transaction.atomic
def cancel_transfer(*, company_id, actor_id, transfer_id) -> Transfer:
    """Отмена до отправки. После отправки отмены нет — только подтверждение или расхождение."""
    _visible_transfer(company_id, actor_id, transfer_id)
    t = _transfer(company_id, transfer_id, for_update=True)
    if not _is_ceo() and actor_id not in (t.created_by_id, t.sender_id):
        raise Forbidden("Отменить передачу может создатель, отправитель или директор")
    if t.status == TransferStatus.CANCELLED:
        return t
    if t.status != TransferStatus.CREATED:
        raise InvalidState("Отменить можно только неотправленную передачу")
    t.status = TransferStatus.CANCELLED
    t.save(update_fields=["status"])
    audit.record("treasury.transfer_cancelled", company_id=company_id, actor_id=actor_id, object_type="transfer",
                 object_id=str(t.pk))
    treasury_hooks.notify_transfer(treasury_hooks.CANCELLED, t)
    return t


@transaction.atomic
def resolve_discrepancy(*, company_id, actor_id, transfer_id, resolution, adjustment_id, idempotency_key,
                        reason) -> Transfer:
    """Решение директора по расхождению (по утверждённой корректировке): RETURN — разница осталась у отправителя
    (Дт источник / Кт 1040); LOSS — потеря (Дт 6090 / Кт 1040)."""
    _require_ceo()
    if resolution not in ("RETURN", "LOSS"):
        raise TreasuryError("Недопустимое решение по расхождению")
    if adjustment_id is None or not reason or not reason.strip():
        raise TreasuryError("Нужны утверждённая корректировка и причина")
    t = _transfer(company_id, transfer_id)
    ledger_hooks.validate_adjustment(company_id, adjustment_id, target_type="transfer", target_id=t.pk)
    transit = get_transit_account(company_id, t.currency)
    src_id = t.source_account_id
    accounts = lock_accounts(company_id, [src_id, transit.pk])
    t = _transfer(company_id, transfer_id, for_update=True)
    if t.status != TransferStatus.DISCREPANCY:
        raise InvalidState("По передаче нет расхождения")
    if t.discrepancy_resolution:
        if t.discrepancy_resolution == resolution:
            return t
        raise InvalidState("Расхождение уже урегулировано")
    diff = t.amount - t.received_amount
    recv_base = t.receive_entry_id and EntryLine.unscoped.filter(
        entry_id=t.receive_entry_id, side="DEBIT").aggregate(s=Sum("amount_base"))["s"] or ZERO
    base = t.amount_base - recv_base
    src = accounts[src_id]
    credit = _money_line(transit, "CREDIT", diff, base, t.payment_request_id)
    if resolution == "RETURN":
        op, debit = "TRANSFER_DISC_RETURN", _money_line(src, "DEBIT", diff, base, t.payment_request_id)
        if t.kind == TransferKind.ADVANCE_ISSUE:
            restore_reservation(company_id=company_id, actor_id=actor_id, payment_request_id=t.payment_request_id,
                                amount=diff, reason=f"Расхождение передачи №{t.number}: возврат отправителю")
    else:
        op, debit = "TRANSFER_DISC_LOSS", Line("6090", "DEBIT", base)
    if diff > 0:
        ledger.post_entry(
            company_id=company_id, actor_id=actor_id, operation_type=op, entry_date=business_today(),
            idempotency_key=f"transfer:{t.pk}:resolve", source_type="transfer", source_id=t.pk,
            adjustment_id=adjustment_id, approved_by_id=actor_id, description=reason, lines=[debit, credit])
    t.discrepancy_resolution, t.resolved_at = resolution, timezone.now()
    t.save(update_fields=["discrepancy_resolution", "resolved_at"])
    audit.record("treasury.transfer_discrepancy_resolved", company_id=company_id, actor_id=actor_id,
                 object_type="transfer", object_id=str(t.pk),
                 data={"resolution": resolution, "reason": reason, "adjustment_id": str(adjustment_id)})
    treasury_hooks.notify_transfer(treasury_hooks.RESOLVED, t)
    return t


@transaction.atomic
def instant_transfer(*, company_id, actor_id, from_account_id, to_account_id, amount, purpose,
                     idempotency_key) -> Transfer:
    """Передача одним действием директора между 1005 / домашней кассой / банком, без 1040 (решение №5)."""
    if not _is_ceo():
        raise NotFound("Не найдено")  # для остальных ролей этих счетов и действия не существует
    amount = _positive(amount)
    existing = Transfer.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key).first()
    if existing is not None:
        if (existing.kind, existing.source_account_id, existing.target_account_id, existing.amount) != (
                TransferKind.INSTANT, from_account_id, to_account_id, amount):
            raise IdempotencyConflict("Ключ идемпотентности уже использован с другим содержимым")
        return existing
    accounts = lock_accounts(company_id, [from_account_id, to_account_id])
    src, dst = accounts[from_account_id], accounts[to_account_id]
    if (src.pk == dst.pk or src.kind not in INSTANT_KINDS or dst.kind not in INSTANT_KINDS
            or not (src.is_confidential or dst.is_confidential) or src.currency != dst.currency):
        raise InstantNotAllowed("Мгновенная передача возможна только между счетами директора и банком в одной валюте")
    base = carrying_base(src, _balance_row(src), amount)
    t = Transfer(
        company_id=company_id, number=CONFIDENTIAL_NUMBER_BASE + next_number("transfer_confidential", 0, company_id),
        kind=TransferKind.INSTANT,
        currency=src.currency, amount=amount, amount_base=base, received_amount=amount,
        purpose=(purpose or "").strip() or "Мгновенная передача", status=TransferStatus.RECEIVED, sender_id=actor_id,
        receiver_id=actor_id, created_by_id=actor_id, sent_at=timezone.now(), confirmed_at=timezone.now(),
        is_confidential=True, idempotency_key=idempotency_key, send_key=idempotency_key,
        confirm_key=idempotency_key,
    )
    t.set_sides(src, dst)
    t.save(force_insert=True)
    t.save_hidden_side()
    entry = ledger.post_entry(
        company_id=company_id, actor_id=actor_id, operation_type="TRANSFER_INSTANT", entry_date=business_today(),
        idempotency_key=f"transfer:{t.pk}:instant", source_type="transfer", source_id=t.pk,
        description=f"Передача №{t.number}", approved_by_id=actor_id,
        lines=[_money_line(dst, "DEBIT", amount, base), _money_line(src, "CREDIT", amount, base)],
    )
    t.send_entry = t.receive_entry = entry
    t.save(update_fields=["send_entry", "receive_entry"])
    audit.record("treasury.transfer_instant", company_id=company_id, actor_id=actor_id, object_type="transfer",
                 object_id=str(t.pk))
    return t


# ---------------------------------------------------------------- оплаты и поступления

def _operate_account(company_id, actor_id, money_account_id) -> MoneyAccount:
    acc = _account(company_id, money_account_id)
    if acc.kind == K.TRANSIT:
        raise TreasuryError("Операции с транзитным счётом выполняет только система")
    if not _is_ceo() and acc.responsible_user_id != actor_id:
        raise NotFound("Счёт не найден")
    return lock_accounts(company_id, [acc.pk])[acc.pk]


@transaction.atomic
def pay_from_account(*, company_id, actor_id, money_account_id, amount, counterparty_id, payment_request_id,
                     operation_type, entry_date, idempotency_key, project_id=None, over_limit=False,
                     description=""):
    """Оплата поставщику: Дт 1210 / Кт денежный счёт (включая подотчёт). Расход здесь НЕ признаётся (решение №37).

    Резерв заявки уменьшает вызывающий (`consume_reservation`) — для прямых оплат, не из подотчёта.
    """
    kind = PAY_OP_KIND.get(operation_type)
    if kind is None:
        raise TreasuryError("Недопустимый тип операции оплаты")
    amount = _positive(amount)
    acc = _operate_account(company_id, actor_id, money_account_id)
    if acc.kind != kind:
        raise TreasuryError("Тип операции не соответствует виду счёта")
    base = carrying_base(acc, _balance_row(acc), amount)
    replay = _posted_before(company_id, idempotency_key)
    entry = ledger.post_entry(
        company_id=company_id, actor_id=actor_id, operation_type=operation_type, entry_date=entry_date,
        idempotency_key=idempotency_key, source_type="payment_request" if payment_request_id else "",
        source_id=payment_request_id,
        description=(("[СВЕРХ ЛИМИТА] " if over_limit else "") + description).strip(),
        lines=[
            Line("1210", "DEBIT", amount, acc.currency, amount_base=base, counterparty_id=counterparty_id,
                 project_id=project_id, payment_request_id=payment_request_id,
                 fx_rate_source=None if acc.currency == BASE else "CARRYING"),
            _money_line(acc, "CREDIT", amount, base, payment_request_id),
        ],
    )
    if not replay:
        _audit_entry("treasury.payment_made", company_id, actor_id, entry, money_account_id=str(acc.pk),
                     payment_request_id=str(payment_request_id or ""), over_limit=bool(over_limit))
    if over_limit and not replay:
        audit.record("treasury.payment_over_limit", company_id=company_id, actor_id=actor_id,
                     object_type="journal_entry", object_id=str(entry.pk),
                     data={"payment_request_id": str(payment_request_id or "")})
    return entry


@transaction.atomic
def receive_to_account(*, company_id, actor_id, money_account_id, amount, credit_line: Line, operation_type,
                       entry_date, idempotency_key, description="", source_type="", source_id=None,
                       extra_credit_lines: list[Line] | tuple = (), is_confidential: bool = False,
                       settle_at_rate: bool = False, fx_analytics: dict | None = None):
    """Поступление на счёт: Дт денежный счёт / Кт переданная строка (аванс заказчика, возврат поставщика…).

    `settle_at_rate=True` (погашение валютной дебиторки, находка R2): деньги приходуются по курсу даты
    поступления (`credit_line.fx_rate` или курс на `entry_date`), кредитовые строки — по своей балансовой
    стоимости (`amount_base` обязателен у каждой), разница — реализованная курсовая 4030 (доход) или 6050
    (расход) в той же проводке. `fx_analytics` — аналитика строки курсовой разницы (проект, контрагент).
    В базовой валюте флаг ничего не меняет.

    `extra_credit_lines` — дополнительные кредитовые строки той же проводки: поступление от заказчика сверх
    дебиторки идёт одной проводкой Дт деньги / Кт 1200 + Кт 2020 (матрица `ACCOUNTING_RULES.md`). `amount` —
    вся сумма поступления; сумма всех кредитовых строк должна ей равняться. Курс в валютном поступлении един
    для всех строк и берётся из `credit_line`.

    `source_type`/`source_id` — объект-владелец проводки (например, "payment_request" для возврата поставщика):
    по нему при сторно вызывается обработчик владельца (`adjustments.hooks.register_reversal_handler`).
    """
    amount = _positive(amount)
    acc = _operate_account(company_id, actor_id, money_account_id)
    credits = [credit_line, *extra_credit_lines]
    if any(c.side != "CREDIT" or c.currency != acc.currency or money(c.amount) <= 0 for c in credits):
        raise InvalidLine("Кредитовая строка не соответствует сумме и валюте поступления")
    if sum((money(c.amount) for c in credits), Decimal("0.00")) != amount:
        raise InvalidLine("Кредитовая строка не соответствует сумме и валюте поступления")
    fx_lines: list[Line] = []
    debit_rate, debit_source = credit_line.fx_rate, credit_line.fx_rate_source
    if acc.currency == BASE:
        base = amount
    elif settle_at_rate:
        if any(c.amount_base is None for c in credits):
            raise InvalidLine("Для погашения по курсу у кредитовых строк нужна балансовая стоимость")
        rate = credit_line.fx_rate or get_rate(company_id, acc.currency, entry_date)
        if rate is None:
            raise FxRateRequired("Не задан курс валюты на дату поступления")
        base = (amount * Decimal(str(rate))).quantize(CENT, rounding=ROUND_HALF_UP)
        diff = base - sum((money(c.amount_base) for c in credits), Decimal("0.00"))
        extra = fx_analytics or {}
        if diff > 0:
            fx_lines.append(Line("4030", "CREDIT", diff, **extra))
        elif diff < 0:
            fx_lines.append(Line("6050", "DEBIT", -diff, **extra))
        debit_rate, debit_source = Decimal(str(rate)), credit_line.fx_rate_source or "NBT"
    elif len(credits) == 1 and credit_line.amount_base is not None:
        base = money(credit_line.amount_base)
    elif len(credits) > 1 and all(c.amount_base is not None for c in credits):
        base = sum((money(c.amount_base) for c in credits), Decimal("0.00"))
    else:
        rate = credit_line.fx_rate or get_rate(company_id, acc.currency, entry_date)
        if rate is None:
            raise FxRateRequired("Не задан курс валюты на дату поступления")
        base = (amount * Decimal(str(rate))).quantize(CENT, rounding=ROUND_HALF_UP)
        # Эквиваленты строк считаются тем же курсом; остаток округления ложится на последнюю строку, чтобы проводка
        # сошлась в базовой валюте до копейки. Для единственной строки — тоже: без эквивалента post_entry отвергал
        # валютную строку, взявшую курс из справочника (поступление в валюте без явного курса было невозможно).
        left, priced = base, []
        for i, c in enumerate(credits):
            part = left if i == len(credits) - 1 else (
                money(c.amount) * Decimal(str(rate))).quantize(CENT, rounding=ROUND_HALF_UP)
            priced.append(dataclasses.replace(c, amount_base=part))
            left -= part
        credits = priced
    debit = Line(account=acc.ledger_code, side="DEBIT", amount=amount, currency=acc.currency, amount_base=base,
                 fx_rate=None if settle_at_rate else debit_rate, fx_rate_source=debit_source,
                 fx_rate_date=credit_line.fx_rate_date, money_account_id=acc.pk,
                 employee_id=acc.employee_id if acc.kind == K.ACCOUNTABLE else None,
                 payment_request_id=credit_line.payment_request_id)
    replay = _posted_before(company_id, idempotency_key)
    entry = ledger.post_entry(
        company_id=company_id, actor_id=actor_id, operation_type=operation_type, entry_date=entry_date,
        idempotency_key=idempotency_key, description=description, source_type=source_type or "",
        source_id=source_id, lines=[debit, *credits, *fx_lines], is_confidential=is_confidential)
    if not replay:
        _audit_entry("treasury.money_received", company_id, actor_id, entry, money_account_id=str(acc.pk))
    return entry


# Выплаты со счёта, не являющиеся оплатой поставщику (та идёт через pay_from_account и 1210).
PAYOUT_OPS = frozenset({
    "CUST_REFUND_ADV", "CUST_REFUND_REV", "TAX_PAY", "BANK_FEE", "PAYROLL_PAY", "PAYROLL_ADVANCE",
    "PAYROLL_WITHHOLD_ACCOUNTABLE",  # №84: Дт 2030 / Кт 1100 (ACCOUNTING_RULES §9)
    "LOAN_PRINCIPAL_PAY", "LOAN_INTEREST_PAY", "OWNER_LOAN_REPAY", "DIR_INVEST_RETURN", "DIR_PERSONAL_EXPENSE",
    "DIR_SALARY_PAY", "DIR_SETTLE_OUT",
})


@transaction.atomic
def pay_out_from_account(*, company_id, actor_id, money_account_id, amount, debit_line: Line, operation_type,
                         entry_date, idempotency_key, description="", approved_by_id=None, source_type="",
                         source_id=None, is_confidential: bool = False):
    """Выплата со счёта: Дт переданная строка / Кт денежный счёт (возврат аванса заказчику Дт 2020 и т. п.).

    Зеркало receive_to_account. Денежная сторона — по балансовой стоимости счёта. Для валютного счёта, если
    дебетовая строка несёт собственный эквивалент (стоимость погашаемой статьи), разница проводится как
    реализованная курсовая: 4030 (прибыль) или 6050 (убыток).
    """
    if operation_type not in PAYOUT_OPS:
        raise TreasuryError("Недопустимый тип операции выплаты")
    amount = _positive(amount)
    if debit_line.side != "DEBIT" or debit_line.money_account_id or money(debit_line.amount) != amount:
        raise InvalidLine("Дебетовая строка не соответствует сумме выплаты")
    acc = _operate_account(company_id, actor_id, money_account_id)
    if (debit_line.currency or BASE).upper() != acc.currency:
        raise InvalidLine("Валюта дебетовой строки не совпадает с валютой счёта")
    carrying = carrying_base(acc, _balance_row(acc), amount)
    lines = [debit_line, _money_line(acc, "CREDIT", amount, carrying)]
    if acc.currency != BASE:
        if debit_line.amount_base is None and debit_line.fx_rate is None:
            lines[0] = dataclasses.replace(debit_line, amount_base=carrying, fx_rate_source="CARRYING")
        else:
            base = (money(debit_line.amount_base) if debit_line.amount_base is not None
                    else (amount * Decimal(str(debit_line.fx_rate))).quantize(CENT, rounding=ROUND_HALF_UP))
            diff = base - carrying
            if diff > 0:
                lines.append(Line("4030", "CREDIT", diff))
            elif diff < 0:
                lines.append(Line("6050", "DEBIT", -diff))
    replay = _posted_before(company_id, idempotency_key)
    entry = ledger.post_entry(
        company_id=company_id, actor_id=actor_id, operation_type=operation_type, entry_date=entry_date,
        idempotency_key=idempotency_key, description=description, approved_by_id=approved_by_id,
        source_type=source_type, source_id=source_id, lines=lines, is_confidential=is_confidential)
    if not replay:
        _audit_entry("treasury.money_paid_out", company_id, actor_id, entry, money_account_id=str(acc.pk))
    return entry


# ---------------------------------------------------------------- резервы и фонд валюты

@dataclass(frozen=True)
class FundSnapshot:
    total: Decimal
    reserved_funded: Decimal
    free: Decimal
    unfunded: Decimal


def _fund_lock(company_id, currency):
    """Сериализует решения по фонду валюты (утверждения заявок) внутри компании."""
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"fund:{company_id}:{currency}"])


def _snapshot(company_id, currency) -> FundSnapshot:
    total = MoneyAccountBalance.unscoped.filter(
        company_id=company_id, money_account__kind__in=FUND_KINDS, money_account__currency=currency
    ).aggregate(s=Sum("balance"))["s"] or ZERO
    agg = Reservation.unscoped.filter(company_id=company_id, currency=currency, status=ReservationStatus.ACTIVE)
    funded = agg.filter(funding_mode=FundingMode.FUNDED).aggregate(s=Sum("amount"))["s"] or ZERO
    future = agg.filter(funding_mode=FundingMode.FUTURE_FUNDING).aggregate(s=Sum("amount"))["s"] or ZERO
    return FundSnapshot(total=total, reserved_funded=funded, free=total - funded, unfunded=future)


def free_funds(*, company_id, currency) -> FundSnapshot:
    """Фонд валюты (1005 + 1010 + 1020 + 1030), резервы и свободные средства. Только CEO: раскрывает общий остаток."""
    _require_ceo()
    return _snapshot(company_id, currency.upper())


def has_sufficient_funds(*, company_id, currency, amount) -> bool:
    """Хватает ли свободных средств фонда. Сумм не раскрывает; доступно только в контексте CEO
    (вопрос 11 о сигнале для бухгалтера не утверждён — действует строгий вариант)."""
    _require_ceo()
    return _snapshot(company_id, currency.upper()).free >= money(amount)


@transaction.atomic
def create_reservation(*, company_id, actor_id, payment_request_id, currency, amount, funding_mode) -> Reservation:
    """Резерв при утверждении заявки (только CEO). FUNDED требует свободных средств фонда; при нехватке директор
    выбирает FUTURE_FUNDING — такой резерв не показывается как обеспеченный деньгами."""
    _require_ceo()
    amount, currency = _positive(amount), currency.upper()
    if funding_mode not in FundingMode.values:
        raise TreasuryError("Недопустимый режим финансирования")
    _fund_lock(company_id, currency)
    existing = Reservation.unscoped.filter(company_id=company_id, payment_request_id=payment_request_id,
                                           status=ReservationStatus.ACTIVE).first()
    if existing is not None:
        if (existing.currency, existing.initial_amount, existing.funding_mode) == (currency, amount, funding_mode):
            return existing
        raise InvalidState("По заявке уже есть активный резерв")
    if funding_mode == FundingMode.FUNDED and _snapshot(company_id, currency).free < amount:
        raise InsufficientFreeFunds("Свободных средств недостаточно: утвердите с будущим финансированием")
    r = Reservation.unscoped.create(company_id=company_id, payment_request_id=payment_request_id, currency=currency,
                                    initial_amount=amount, amount=amount, funding_mode=funding_mode,
                                    created_by_id=actor_id)
    ReservationEvent.unscoped.create(company_id=company_id, reservation=r, delta=amount, reason="Утверждение заявки",
                                     created_by_id=actor_id)
    _audit_reservation("treasury.reservation_created", r, actor_id, amount, "Утверждение заявки")
    return r


def _active_reservation(company_id, payment_request_id):
    if payment_request_id is None:
        return None
    return Reservation.unscoped.select_for_update().filter(
        company_id=company_id, payment_request_id=payment_request_id, status=ReservationStatus.ACTIVE).first()


def _change(r, delta, reason, actor_id, entry_id):
    if delta == 0:
        return r
    r.amount += delta
    r.save(update_fields=["amount"])
    ReservationEvent.unscoped.create(company_id=r.company_id, reservation=r, delta=delta, reason=reason,
                                     entry_id=entry_id, created_by_id=actor_id)
    _audit_reservation("treasury.reservation_consumed" if delta < 0 else "treasury.reservation_restored", r,
                       actor_id, delta, reason)
    return r


@transaction.atomic
def consume_reservation(*, company_id, actor_id, payment_request_id, amount, reason, entry_id=None):
    """Уменьшает резерв при оплате или выдаче под отчёт. Сверх остатка резерва (оплата сверх лимита) — до нуля.
    Возвращает резерв или None, если активного резерва нет."""
    r = _active_reservation(company_id, payment_request_id)
    if r is None:
        return None
    return _change(r, -min(_positive(amount), r.amount), reason, actor_id, entry_id)


@transaction.atomic
def restore_reservation(*, company_id, actor_id, payment_request_id, amount, reason, entry_id=None):
    """Восстанавливает резерв при возврате денег в кассу по открытой заявке (не выше утверждённой суммы)."""
    r = _active_reservation(company_id, payment_request_id)
    if r is None:
        return None
    return _change(r, min(_positive(amount), r.initial_amount - r.amount), reason, actor_id, entry_id)


@transaction.atomic
def release_reservation(*, company_id, actor_id, payment_request_id, reason):
    """Освобождает неиспользованный резерв (отмена, закрытие заявки)."""
    r = _active_reservation(company_id, payment_request_id)
    if r is None:
        return None
    _change(r, -r.amount, reason, actor_id, None)
    r.status, r.released_at = ReservationStatus.RELEASED, timezone.now()
    r.save(update_fields=["status", "released_at"])
    _audit_reservation("treasury.reservation_released", r, actor_id, 0, reason)
    return r


# ---------------------------------------------------------------- обмен валют

def _fx_sides(company_id, actor_id, from_account_id, to_account_id):
    a, b = _account(company_id, from_account_id), _account(company_id, to_account_id)
    for acc in (a, b):
        if acc.kind == K.TRANSIT:
            raise TreasuryError("Обмен с транзитным счётом невозможен")
        if not _is_ceo() and acc.responsible_user_id != actor_id:
            raise NotFound("Счёт не найден")
    if a.pk == b.pk or a.currency == b.currency or BASE not in (a.currency, b.currency):
        raise TreasuryError("Обмен выполняется между счётом в TJS и счётом в иностранной валюте")
    return a, b


def quote_exchange(*, company_id, actor_id, from_account_id, to_account_id, amount_from, amount_to) -> dict:
    """Расчёт без проведения: фактический курс, отклонение от справочного курса, ожидаемая курсовая разница."""
    src, dst = _fx_sides(company_id, actor_id, from_account_id, to_account_id)
    amount_from, amount_to = _positive(amount_from), _positive(amount_to)
    foreign, tjs = (amount_from, amount_to) if src.currency != BASE else (amount_to, amount_from)
    rate = (tjs / foreign).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
    fcur = src.currency if src.currency != BASE else dst.currency
    ref = get_rate(company_id, fcur, business_today())
    result = {"actual_rate": rate, "reference_rate": ref,
              "deviation_pct": None if not ref else ((rate - ref) / ref * 100).quantize(CENT),
              "realized_difference": ZERO}
    if src.currency != BASE:
        result["realized_difference"] = amount_to - carrying_base(src, _balance_row(src), amount_from)
    return result


@transaction.atomic
def exchange_currency(*, company_id, actor_id, from_account_id, to_account_id, amount_from, amount_to,
                      idempotency_key, fee=ZERO, fee_currency=None, exchanged_at=None, comment="") -> FxExchange:
    """Обмен валют между двумя счетами одного ответственного.

    Продажа валюты (FX_SELL): Дт TJS (получено) / Кт валюта по балансовой стоимости; разница — 4030 или 6050.
    Покупка валюты (FX_BUY): Дт валюта по уплаченной сумме TJS / Кт TJS; курсовой результат не возникает.
    Комиссия — отдельной проводкой FX_FEE (Дт 6040 / Кт счёт).
    """
    amount_from, amount_to, fee = _positive(amount_from), _positive(amount_to), money(fee or ZERO)
    if fee < 0:
        raise InvalidLine("Комиссия не может быть отрицательной")
    existing = FxExchange.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key).first()
    if existing is not None:
        if (existing.from_account_id, existing.to_account_id, existing.amount_from, existing.amount_to,
                existing.fee) != (from_account_id, to_account_id, amount_from, amount_to, fee):
            raise IdempotencyConflict("Ключ идемпотентности уже использован с другим содержимым")
        return existing
    src, dst = _fx_sides(company_id, actor_id, from_account_id, to_account_id)
    accounts = lock_accounts(company_id, [src.pk, dst.pk])
    src, dst = accounts[src.pk], accounts[dst.pk]
    day = exchanged_at or business_today()
    selling = src.currency != BASE
    foreign, tjs = (amount_from, amount_to) if selling else (amount_to, amount_from)
    from .fx import check_exchange_limit

    check_exchange_limit(company_id, actor_id, tjs, day)
    rate = (tjs / foreign).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
    fx = {"fx_rate": rate, "fx_rate_source": "ACTUAL_DEAL", "fx_rate_date": day}
    if selling:
        carrying = carrying_base(src, _balance_row(src), amount_from)
        diff = amount_to - carrying
        lines = [_money_line(dst, "DEBIT", amount_to, amount_to),
                 _money_line(src, "CREDIT", amount_from, carrying)]
        if diff > 0:
            lines.append(Line("4030", "CREDIT", diff))
        elif diff < 0:
            lines.append(Line("6050", "DEBIT", -diff))
        op = "FX_SELL"
    else:
        carrying, diff = amount_from, ZERO
        lines = [Line(dst.ledger_code, "DEBIT", amount_to, dst.currency, amount_base=amount_from,
                      money_account_id=dst.pk, employee_id=dst.employee_id if dst.kind == K.ACCOUNTABLE else None,
                      **fx),
                 _money_line(src, "CREDIT", amount_from, amount_from)]
        op = "FX_BUY"
    entry = ledger.post_entry(company_id=company_id, actor_id=actor_id, operation_type=op, entry_date=day,
                              idempotency_key=f"fx:{idempotency_key}", description=comment or "Обмен валют",
                              source_type="fx_exchange", lines=lines)
    fee_entry, fee_currency = None, (fee_currency or BASE).upper()
    if fee > 0:
        fee_acc = src if src.currency == fee_currency else dst if dst.currency == fee_currency else None
        if fee_acc is None:
            raise TreasuryError("Валюта комиссии должна совпадать с валютой одного из счетов обмена")
        fee_base = carrying_base(fee_acc, _balance_row(fee_acc), fee)
        fee_entry = ledger.post_entry(
            company_id=company_id, actor_id=actor_id, operation_type="FX_FEE", entry_date=day,
            idempotency_key=f"fx:{idempotency_key}:fee", description="Комиссия за обмен валют",
            source_type="fx_exchange",
            lines=[Line("6040", "DEBIT", fee_base), _money_line(fee_acc, "CREDIT", fee, fee_base)])
    x = FxExchange.unscoped.create(
        company_id=company_id, from_account=src, to_account=dst, amount_from=amount_from, amount_to=amount_to,
        actual_rate=rate, carrying_base=carrying, realized_difference=diff, fee=fee,
        fee_currency=fee_currency if fee > 0 else "", exchanged_at=day, responsible_id=actor_id, comment=comment,
        entry=entry, fee_entry=fee_entry, is_confidential=src.is_confidential or dst.is_confidential,
        idempotency_key=idempotency_key)
    audit.record("treasury.fx_exchange", company_id=company_id, actor_id=actor_id, object_type="fx_exchange",
                 object_id=str(x.pk), data={"operation": op})
    return x


# ---------------------------------------------------------------- ежедневная сверка кассы

ISSUED_OPS = {"TRANSFER_SEND", "ADV_ISSUE_SEND", "ADV_ISSUE_BANK", "ADV_ISSUE_CEO"}
RETURN_OPS = {"ADV_RETURN_RECEIVE", "SUP_REFUND_CASH", "TRANSFER_DISC_RETURN"}
FX_OPS = {"FX_BUY", "FX_SELL", "FX_FEE"}


def reconciliation_preview(*, company_id, actor_id, money_account_id, day: dt.date) -> dict:
    """Расчётные данные дня из главной книги (не из кэша остатков)."""
    acc = _account(company_id, money_account_id)
    if not _is_ceo() and acc.responsible_user_id != actor_id:
        raise NotFound("Счёт не найден")
    lines = EntryLine.unscoped.filter(company_id=company_id, money_account_id=acc.pk, account_code=acc.ledger_code)

    def total(qs, side):
        return qs.filter(side=side).aggregate(s=Sum("amount"))["s"] or ZERO

    before = lines.filter(entry_date__lt=day)
    opening = total(before, "DEBIT") - total(before, "CREDIT")
    today = lines.filter(entry_date=day)
    op = "entry__operation_type"
    fx, ret = today.filter(**{f"{op}__in": FX_OPS}), today.filter(**{f"{op}__in": RETURN_OPS})
    pay, issued = today.filter(**{f"{op}__startswith": "PAY_"}), today.filter(**{f"{op}__in": ISSUED_OPS})
    credits_total = total(today, "CREDIT")
    data = {
        "opening": opening,
        "received": total(today, "DEBIT") - total(fx, "DEBIT") - total(ret, "DEBIT"),
        "issued": total(issued, "CREDIT"),
        "paid": total(pay, "CREDIT"),
        "returned": total(ret, "DEBIT"),
        "fx_in": total(fx, "DEBIT"),
        "fx_out": total(fx, "CREDIT"),
        "other_in": ZERO,
        "other_out": credits_total - total(issued, "CREDIT") - total(pay, "CREDIT") - total(fx, "CREDIT"),
    }
    data["calculated"] = opening + total(today, "DEBIT") - total(today, "CREDIT")
    data["currency"] = acc.currency
    return data


@transaction.atomic
def reconcile_cash(*, company_id, actor_id, money_account_id, day: dt.date, actual, idempotency_key,
                   explanation="") -> CashReconciliation:
    """Фиксация сверки дня. При расхождении остаток НЕ исправляется: статус DISCREPANCY, событие для директора;
    исправление — только утверждённой корректировкой (CASH_SHORTAGE / CASH_SURPLUS). Совпадение закрывает день."""
    existing = CashReconciliation.unscoped.filter(company_id=company_id, idempotency_key=idempotency_key).first()
    if existing is not None:
        if existing.money_account_id != money_account_id or existing.day != day:
            raise IdempotencyConflict("Ключ идемпотентности уже использован с другим содержимым")
        return existing
    actual = money(actual)
    if actual < 0 or actual != Decimal(str(actual)):
        raise InvalidLine("Недопустимый фактический остаток")
    if day > business_today():
        raise TreasuryError("Нельзя сверить будущий день")
    acc = _account(company_id, money_account_id)
    if acc.kind not in (K.OFFICE_CASH, K.HOME_CASH, K.CEO_ON_HAND, K.BANK):
        raise TreasuryError("Сверка выполняется для касс и банковских счетов")
    if not _is_ceo() and (current_role() != "CASHIER" or acc.responsible_user_id != actor_id):
        raise NotFound("Счёт не найден")
    acc = lock_accounts(company_id, [acc.pk])[acc.pk]
    if CashReconciliation.unscoped.filter(money_account=acc, day=day).exists():
        raise AlreadyReconciled("Сверка за этот день уже зафиксирована")
    p = reconciliation_preview(company_id=company_id, actor_id=actor_id, money_account_id=acc.pk, day=day)
    diff = actual - p["calculated"]
    status = ReconciliationStatus.MATCHED if diff == 0 else ReconciliationStatus.DISCREPANCY
    rec = CashReconciliation.unscoped.create(
        company_id=company_id, money_account=acc, day=day, actual=actual, difference=diff, status=status,
        explanation=explanation, confirmed_by_id=actor_id, is_confidential=acc.is_confidential,
        idempotency_key=idempotency_key,
        **{k: p[k] for k in ("opening", "received", "issued", "paid", "returned", "fx_in", "fx_out", "other_in",
                             "other_out", "calculated")})
    if status == ReconciliationStatus.MATCHED:
        acc.last_reconciled_at = timezone.now()
        acc.save(update_fields=["last_reconciled_at"])
        ledger.close_period(company_id=company_id, actor_id=actor_id, period_type="DAY", start_date=day,
                            end_date=day, money_account_id=acc.pk)
    audit.record("treasury.cash_reconciled" if diff == 0 else "treasury.cash_discrepancy", company_id=company_id,
                 actor_id=actor_id, object_type="cash_reconciliation", object_id=str(rec.pk),
                 data={"status": status, "day": str(day)})
    return rec



# ---------------------------------------------------------------- корректировки и закрытие периода

def reconciliation_for_adjustment(*, company_id, actor_id, reconciliation_id) -> CashReconciliation:
    """Сверка, по которой текущий пользователь может запросить корректировку: директор — любая,
    кассир — по своей кассе. Скрытое и чужое не существует."""
    qs = CashReconciliation.unscoped.filter(company_id=company_id, pk=reconciliation_id)
    if not _is_ceo():
        qs = qs.filter(is_confidential=False, money_account__responsible_user_id=actor_id)
        if current_role() != "CASHIER":
            qs = qs.none()
    rec = qs.first()
    if rec is None:
        raise NotFound("Сверка не найдена")
    return rec


@transaction.atomic
def explain_reconciliation(*, company_id, actor_id, reconciliation_id, text) -> ReconciliationNote:
    """Объяснение расхождения: кассир — по своей кассе, директор — по любой. Остаток не меняется."""
    rec = reconciliation_for_adjustment(company_id=company_id, actor_id=actor_id,
                                        reconciliation_id=reconciliation_id)
    if rec.status != ReconciliationStatus.DISCREPANCY:
        raise InvalidState("По сверке нет расхождения")
    if not text or not text.strip():
        raise TreasuryError("Не указано объяснение")
    note = ReconciliationNote.unscoped.create(company_id=company_id, reconciliation=rec, text=text.strip(),
                                              author_id=actor_id, is_confidential=rec.is_confidential)
    audit.record("treasury.cash_discrepancy_explained", company_id=company_id, actor_id=actor_id,
                 object_type="cash_reconciliation", object_id=str(rec.pk))
    return note


def accounts_for_adjustment(*, company_id, target_type, target_id) -> set:
    """Денежные счета, которые затронет корректировка по сверке или передаче (для единого порядка блокировок)."""
    if target_type == "cash_reconciliation":
        rec = CashReconciliation.unscoped.filter(company_id=company_id, pk=target_id).first()
        return {rec.money_account_id} if rec else set()
    if target_type == "transfer":
        t = Transfer.unscoped.filter(company_id=company_id, pk=target_id).first()
        return {t.source_account_id, get_transit_account(company_id, t.currency).pk} if t else set()
    return set()


@transaction.atomic
def post_cash_correction(*, company_id, actor_id, reconciliation_id, adjustment_id, reason) -> JournalEntry:
    """Кассовая недостача (Дт 6090 / Кт касса) или излишек (Дт касса / Кт 6090) по расхождению сверки.
    Только по утверждённой корректировке именно этой сверки; одна проводка на сверку."""
    _require_ceo()
    rec = CashReconciliation.unscoped.filter(company_id=company_id, pk=reconciliation_id).first()
    if rec is None:
        raise NotFound("Сверка не найдена")
    if rec.status != ReconciliationStatus.DISCREPANCY or rec.difference == 0:
        raise InvalidState("По сверке нет расхождения")
    ledger_hooks.validate_adjustment(company_id, adjustment_id, target_type="cash_reconciliation", target_id=rec.pk)
    acc = lock_accounts(company_id, [rec.money_account_id])[rec.money_account_id]
    amount = abs(rec.difference)
    if rec.difference < 0:
        base = carrying_base(acc, _balance_row(acc), amount)
        op, lines = "CASH_SHORTAGE", [Line("6090", "DEBIT", base), _money_line(acc, "CREDIT", amount, base)]
    else:
        rate = get_rate(company_id, acc.currency, business_today())
        if rate is None:
            raise FxRateRequired("Не задан курс валюты на дату операции")
        base = (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        op, lines = "CASH_SURPLUS", [_money_line(acc, "DEBIT", amount, base), Line("6090", "CREDIT", base)]
    replay = _posted_before(company_id, f"cash-correction:{rec.pk}")
    entry = ledger.post_entry(
        company_id=company_id, actor_id=actor_id, operation_type=op, entry_date=business_today(), lines=lines,
        idempotency_key=f"cash-correction:{rec.pk}", description=reason, source_type="cash_reconciliation",
        source_id=rec.pk, adjustment_id=adjustment_id, approved_by_id=actor_id)
    if not replay:
        audit.record("treasury.cash_correction_posted", company_id=company_id, actor_id=actor_id,
                     object_type="cash_reconciliation", object_id=str(rec.pk),
                     data={"operation_type": op, "entry_id": str(entry.pk), "adjustment_id": str(adjustment_id),
                           "reason": reason})
    return entry


def reversal_guard(entry):
    """Проводки передач и обмена исправляются своими командами (расхождение, обратная передача, обратный обмен),
    а не сторно по корректировке: иначе состояние передачи/резерва разойдётся с книгой."""
    if entry.source_type in ("transfer", "fx_exchange"):
        return "Операция исправляется обратной передачей или обменом, а не сторно"
    if entry.source_type == "fx_revaluation":
        return "Переоценка исправляется новой переоценкой по верному курсу, а не сторно"
    return None


def close_checks(company_id, period_type, start_date, end_date) -> list:
    """Пункты чек-листа закрытия месяца/года, за которые отвечает казначейство (docs/WORKFLOWS.md §9.1)."""
    from apps.ledger.periods import CloseIssue

    issues = []
    cash_kinds = (K.OFFICE_CASH, K.HOME_CASH, K.CEO_ON_HAND)
    accounts = {a.pk: a for a in MoneyAccount.unscoped.filter(company_id=company_id, kind__in=[*cash_kinds, K.BANK])}
    # Исторические проводки 2026 (и их сторно) физически сверить по дням нельзя: их контроль — сверка остатков
    # на 31.12.2026 при замене источника остатков (канон §9.3). Сторно временных остатков — то же самое.
    moves = (EntryLine.unscoped.filter(company_id=company_id, money_account_id__in=list(accounts),
                                       entry_date__gte=start_date, entry_date__lte=end_date)
             .exclude(entry__is_historical=True)
             .exclude(entry__operation_type="REVERSAL", entry__reversal_of__operation_type="OPENING_PROVISIONAL")
             .values_list("money_account_id", "entry_date").distinct())
    recs = {(r.money_account_id, r.day): r for r in CashReconciliation.unscoped.filter(
        company_id=company_id, day__gte=start_date, day__lte=end_date)}
    unreconciled, bank_last_move, bank_last_rec = [], {}, {}
    for acc_id, day in moves:
        if accounts[acc_id].kind == K.BANK:
            bank_last_move[acc_id] = max(day, bank_last_move.get(acc_id, day))
        elif (acc_id, day) not in recs:
            unreconciled.append(f"{acc_id}:{day}")
    for (acc_id, day) in recs:
        bank_last_rec[acc_id] = max(day, bank_last_rec.get(acc_id, day))
    if unreconciled:
        issues.append(CloseIssue("cash_days_unreconciled", "Есть дни с движением по кассе без сверки",
                                 len(unreconciled), True, tuple(sorted(unreconciled))))
    banks = [str(a) for a, day in bank_last_move.items() if bank_last_rec.get(a) is None or bank_last_rec[a] < day]
    if banks:
        issues.append(CloseIssue("bank_unreconciled", "Банковские счета не сверены с выписками", len(banks), True,
                                 tuple(banks)))
    open_disc = [r.pk for r in recs.values() if r.status == ReconciliationStatus.DISCREPANCY
                 and not _correction_posted(company_id, r.pk)]
    if open_disc:
        issues.append(CloseIssue("cash_discrepancies", "Есть неурегулированные расхождения сверки", len(open_disc),
                                 True, tuple(open_disc)))
    pending = Transfer.unscoped.filter(company_id=company_id, sent_at__date__lte=end_date).filter(
        Q(status__in=[TransferStatus.SENT, TransferStatus.AWAITING_CONFIRMATION])
        | Q(status=TransferStatus.DISCREPANCY, discrepancy_resolution=""))
    if pending.exists():
        issues.append(CloseIssue("transfers_unconfirmed", "Есть неподтверждённые передачи и расхождения",
                                 pending.count(), True, tuple(pending.values_list("pk", flat=True)[:50])))
    mismatch = _cache_mismatch(company_id)
    if mismatch:
        issues.append(CloseIssue("balance_cache_mismatch", "Остатки счетов расходятся с главной книгой",
                                 len(mismatch), True, tuple(mismatch)))
    reserved = Reservation.unscoped.filter(company_id=company_id, status=ReservationStatus.ACTIVE)
    if reserved.exists():
        # Резерв — не проводка и не расход (канон §5); в отчёте закрытия показывается явно и переходит в следующий
        # период (WORKFLOWS §9.1 «Результат закрытия»). Закрытие не блокирует.
        issues.append(CloseIssue("active_reservations", "Есть активные резервы под заявки (переходят в следующий "
                                 "период)", reserved.count(), False,
                                 tuple(reserved.values_list("payment_request_id", flat=True)[:50])))
    accountable = MoneyAccountBalance.unscoped.filter(company_id=company_id, money_account__kind=K.ACCOUNTABLE,
                                                      balance__gt=0)
    if accountable.exists():
        issues.append(CloseIssue("accountable_balances", "Подотчётные средства не возвращены и не закрыты "
                                 "документами (переносятся)", accountable.count(), False,
                                 tuple(accountable.values_list("money_account_id", flat=True)[:50])))
    return issues


def _correction_posted(company_id, reconciliation_id) -> bool:
    return JournalEntry.unscoped.filter(company_id=company_id, source_type="cash_reconciliation",
                                        source_id=reconciliation_id, status="POSTED",
                                        operation_type__in=["CASH_SHORTAGE", "CASH_SURPLUS"]).exists()


def _cache_mismatch(company_id) -> list[str]:
    """Сверочная задача инвариантов: кэш остатка каждого счёта равен сальдо его строк в главной книге."""
    sums = {r["money_account_id"]: (r["d"] or ZERO) - (r["c"] or ZERO) for r in
            EntryLine.unscoped.filter(company_id=company_id, money_account_id__isnull=False)
            .values("money_account_id")
            .annotate(d=Sum("amount", filter=Q(side="DEBIT")), c=Sum("amount", filter=Q(side="CREDIT")))}
    return [str(b.money_account_id) for b in MoneyAccountBalance.unscoped.filter(company_id=company_id)
            if b.balance != sums.get(b.money_account_id, ZERO)]
