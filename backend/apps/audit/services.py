"""Журнал аудита с хеш-цепочкой. Запись выполняется в транзакции вызывающей команды."""
import datetime as dt
import hashlib
import json
import zlib
from dataclasses import dataclass

from django.db import connection, transaction
from django.utils import timezone

from apps.core.context import get_context

from . import hooks
from .models import AuditEvent

GENESIS = "0" * 64


def _payload(ev: AuditEvent) -> str:
    return json.dumps(
        {
            "company": str(ev.company_id or ""),
            "seq": ev.seq,
            "at": ev.created_at.astimezone(dt.UTC).isoformat(timespec="microseconds"),
            "actor": str(ev.actor_id or ""),
            "role": ev.actor_role,
            "action": ev.action,
            "otype": ev.object_type,
            "oid": ev.object_id,
            "data": ev.data,
            "ip": ev.ip or "",
            "prev": ev.prev_hash,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )


def compute_hash(ev: AuditEvent) -> str:
    return hashlib.sha256(_payload(ev).encode()).hexdigest()


def record(action, *, company_id=None, actor_id=None, actor_role=None, object_type="", object_id="", data=None,
           ip=None) -> AuditEvent:
    """Добавляет событие в цепочку компании (или системную, если компании нет)."""
    ctx = get_context()
    company_id = company_id or ctx.company_id
    actor_id = actor_id or ctx.user_id
    actor_role = actor_role or ctx.role or ""
    with transaction.atomic():
        with connection.cursor() as cur:
            # Сериализация записи в одну цепочку: блокировка до конца транзакции.
            cur.execute("SELECT pg_advisory_xact_lock(%s)", [zlib.crc32(f"audit:{company_id}".encode())])
        last = AuditEvent.objects.filter(company_id=company_id).order_by("-seq").first()
        ev = AuditEvent(
            company_id=company_id,
            seq=(last.seq + 1) if last else 1,
            created_at=timezone.now(),
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            object_type=object_type,
            object_id=str(object_id or ""),
            data=json.loads(json.dumps(data or {}, default=str)),
            ip=ip,
            prev_hash=last.hash if last else GENESIS,
        )
        ev.hash = compute_hash(ev)
        ev.save(force_insert=True)
        hooks.notify(ev)
        return ev


def record_deferred(action, *, company_id=None, actor_id=None, actor_role=None, **kwargs) -> None:
    """Событие, которое должно сохраниться даже при откате транзакции запроса (отказы, неудачные входы).

    Контекст фиксируется в момент вызова; запись выполняется после транзакции запроса
    в собственной транзакции с контекстом компании события (RLS).
    """
    from apps.core import after_request
    from apps.core.rls import rls_context

    ctx = get_context()
    company_id = company_id or ctx.company_id
    actor_id = actor_id or ctx.user_id
    actor_role = actor_role or ctx.role or ""

    def _write():
        with rls_context(company_id, actor_id, actor_role or None):
            record(action, company_id=company_id, actor_id=actor_id, actor_role=actor_role, **kwargs)

    after_request.defer(_write)


def security_event(request, action: str, *, object_type="", object_id="", data=None) -> None:
    """Для модулей: зафиксировать попытку обращения к закрытому ресурсу перед ответом 404/403."""
    from apps.core.http import client_ip

    user = getattr(request, "user", None)
    authed = bool(user and user.is_authenticated)
    record_deferred(
        action,
        company_id=user.company_id if authed else None,
        actor_id=user.pk if authed else None,
        actor_role=user.role if authed else "",
        object_type=object_type,
        object_id=object_id,
        data=data,
        ip=client_ip(request),
    )


@dataclass
class ChainCheck:
    ok: bool
    checked: int
    broken_seq: int | None = None
    reason: str = ""


def verify_chain(company_id=None) -> ChainCheck:
    """Пересчитывает цепочку: непрерывность номеров, связь prev_hash и хеш каждой записи."""
    prev, expected_seq, n = GENESIS, 1, 0
    for ev in AuditEvent.objects.filter(company_id=company_id).order_by("seq").iterator():
        if ev.seq != expected_seq:
            return ChainCheck(False, n, ev.seq, "пропуск или удаление записи")
        if ev.prev_hash != prev:
            return ChainCheck(False, n, ev.seq, "нарушена связь с предыдущей записью")
        if compute_hash(ev) != ev.hash:
            return ChainCheck(False, n, ev.seq, "содержимое записи изменено")
        prev, expected_seq, n = ev.hash, expected_seq + 1, n + 1
    return ChainCheck(True, n)
