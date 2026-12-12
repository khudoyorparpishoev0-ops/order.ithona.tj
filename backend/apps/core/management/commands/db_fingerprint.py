"""Отпечаток базы для сверки копии с источником: число строк каждой таблицы приложения и итоги главной книги.

    python manage.py db_fingerprint > fingerprint.json          # на источнике, вместе с копией
    DB_NAME=fin_restored python manage.py db_fingerprint --compare fingerprint.json

Отпечаток не содержит финансовых данных построчно: только счётчики строк, суммы оборотов по счетам
(в TJS) и признак сбалансированности каждой проводки. Хранится зашифрованным вместе с копией.
Выполнять ролью-владельцем (под ролью приложения без контекста строки не видны). Только чтение.
Последняя строка при --compare: FINGERPRINT_OK tables=<n> rows=<n> или FINGERPRINT_MISMATCH.
"""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

PREFIXES = ("core_", "identity_", "audit_", "documents_", "ledger_", "treasury_", "adjustments_", "requests_",
            "accountable_", "projects_", "counterparties_", "receivables_", "payables_", "loans_", "payroll_",
            "recurring_", "expenses_", "director_", "catalog_", "reports_", "notifications_", "ai_", "importer_")


def fingerprint() -> dict:
    with connection.cursor() as cur:
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")
        tables = [t for (t,) in cur.fetchall() if t.startswith(PREFIXES)]
        counts = {}
        for t in tables:
            cur.execute(f'SELECT count(*) FROM "{t}"')  # имена — из каталога БД, не из ввода
            counts[t] = cur.fetchone()[0]
        cur.execute(
            "SELECT account_code, "
            "COALESCE(sum(CASE WHEN side = 'DEBIT' THEN amount_base END), 0)::text, "
            "COALESCE(sum(CASE WHEN side = 'CREDIT' THEN amount_base END), 0)::text "
            "FROM ledger_entry_line GROUP BY account_code ORDER BY account_code")
        turnover = {code: {"debit": d, "credit": c} for code, d, c in cur.fetchall()}
        cur.execute(
            "SELECT count(*) FROM (SELECT entry_id FROM ledger_entry_line GROUP BY entry_id "
            "HAVING sum(CASE WHEN side = 'DEBIT' THEN amount_base ELSE -amount_base END) <> 0) s")
        unbalanced = cur.fetchone()[0]
    return {"format": "fin-fingerprint/1", "tables": counts, "ledger_turnover_base": turnover,
            "unbalanced_entries": unbalanced}


class Command(BaseCommand):
    help = "Отпечаток базы (счётчики строк, обороты книги) и сверка с отпечатком источника."

    def add_arguments(self, parser):
        parser.add_argument("--compare", help="Файл отпечатка источника")

    def handle(self, *args, **opts):
        fp = fingerprint()
        if not opts.get("compare"):
            self.stdout.write(json.dumps(fp, ensure_ascii=False, indent=1, sort_keys=True))
            return
        try:
            src = json.loads(Path(opts["compare"]).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CommandError(f"Отпечаток не читается: {exc}") from exc
        problems = []
        for t in sorted(set(src["tables"]) | set(fp["tables"])):
            a, b = src["tables"].get(t), fp["tables"].get(t)
            if a != b:
                problems.append(f"таблица {t}: источник {a}, копия {b}")
        if src["ledger_turnover_base"] != fp["ledger_turnover_base"]:
            problems.append("обороты главной книги по счетам не совпадают")
        if fp["unbalanced_entries"]:
            problems.append(f"несбалансированных проводок: {fp['unbalanced_entries']}")
        rows = sum(fp["tables"].values())
        self.stdout.write(f"tables={len(fp['tables'])} rows={rows} accounts={len(fp['ledger_turnover_base'])} "
                          f"unbalanced={fp['unbalanced_entries']}")
        if problems:
            raise CommandError("FINGERPRINT_MISMATCH\n" + "\n".join(f"- {p}" for p in problems))
        self.stdout.write(f"FINGERPRINT_OK tables={len(fp['tables'])} rows={rows}")
