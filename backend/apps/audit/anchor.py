"""Внешний якорь журнала аудита (D-03).

Хеш-цепочка сама не обнаруживает удаление хвоста: после удаления последних записей оставшаяся
цепочка остаётся согласованной. Якорь — номер и хеш последней записи каждой цепочки, выгруженные
за пределы БД (в хранилище резервных копий, см. infra/backup/backup.sh). Проверка по якорю
обнаруживает и усечение хвоста, и переписывание истории до точки якоря.
"""
import datetime as dt
import hashlib
import json

from django.db import connection

from . import services

FORMAT = "fin-audit-anchor/1"


def _digest(chains: list[dict]) -> str:
    return hashlib.sha256(json.dumps(chains, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build() -> dict:
    """Якорь по всем цепочкам (компании и системная). Запускается ролью-владельцем или вне контекста RLS."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT ON (company_id) company_id, seq, hash FROM audit_event "
            "ORDER BY company_id, seq DESC"
        )
        chains = [{"company": str(c) if c else None, "seq": seq, "hash": h} for c, seq, h in cur.fetchall()]
    chains.sort(key=lambda c: c["company"] or "")
    return {
        "format": FORMAT,
        "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "chains": chains,
        "digest": _digest(chains),
    }


def verify(anchor: dict) -> list[str]:
    """Сверяет БД с якорем. Возвращает список нарушений (пустой — журнал согласован с якорем)."""
    if anchor.get("format") != FORMAT:
        return ["неизвестный формат якоря"]
    chains = anchor.get("chains") or []
    if _digest(chains) != anchor.get("digest"):
        return ["файл якоря повреждён или изменён (не сходится контрольная сумма)"]
    problems = []
    for chain in chains:
        company, label = chain["company"], chain["company"] or "системная"
        with connection.cursor() as cur:
            cur.execute(
                "SELECT hash FROM audit_event WHERE company_id IS NOT DISTINCT FROM %s::uuid AND seq = %s",
                [company, chain["seq"]],
            )
            row = cur.fetchone()
        if row is None:
            problems.append(f"цепочка {label}: запись №{chain['seq']} из якоря отсутствует — журнал усечён")
        elif row[0] != chain["hash"]:
            problems.append(f"цепочка {label}: хеш записи №{chain['seq']} отличается от якоря — история изменена")
        check = services.verify_chain(company)
        if not check.ok:
            problems.append(f"цепочка {label}: нарушена на записи №{check.broken_seq} ({check.reason})")
    return problems
