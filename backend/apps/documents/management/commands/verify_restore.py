"""Сверка восстановленной копии: файлы документов, хеш-цепочка аудита, внешний якорь.

    DB_NAME=fin_restored DOCUMENTS_ROOT=/srv/fin/documents-restored \
        python manage.py verify_restore --anchor /tmp/audit-anchor.json

Проверяет: каждый файл из `documents_stored_file` существует в каталоге документов, его размер и
sha256 совпадают с записью в базе; в каталоге нет файлов, неизвестных базе; каждая цепочка журнала
аудита проходит `verify_chain`; журнал согласован с якорем (если задан `--anchor`).
Только чтение. Выполнять ролью-владельцем: под ролью приложения без контекста данные не видны.
Последняя строка при успехе: RESTORE_VERIFY_OK files=<n> chains=<n> events=<n> anchor=<ok|skipped>
"""
import hashlib
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.audit import anchor as audit_anchor
from apps.audit import services as audit


class Command(BaseCommand):
    help = "Сверяет восстановленную базу и каталог документов: sha256 файлов, цепочку аудита, якорь."

    def add_arguments(self, parser):
        parser.add_argument("--documents-root", help="Каталог документов (по умолчанию DOCUMENTS_ROOT)")
        parser.add_argument("--anchor", help="Расшифрованный файл якоря журнала аудита из копии")

    def handle(self, *args, **opts):
        root = Path(opts.get("documents_root") or settings.DOCUMENTS_ROOT)
        problems = []
        with connection.cursor() as cur:
            cur.execute("SELECT storage_key, sha256, size FROM documents_stored_file ORDER BY 1")
            rows = cur.fetchall()
            cur.execute("SELECT DISTINCT company_id FROM audit_event")
            chains = [r[0] for r in cur.fetchall()]
        known = set()
        for key, sha, size in rows:
            known.add(key)
            path = root / key
            if not path.is_file():
                problems.append(f"документ {key}: файла нет")
                continue
            data = path.read_bytes()
            if len(data) != size:
                problems.append(f"документ {key}: размер {len(data)} вместо {size}")
            elif hashlib.sha256(data).hexdigest() != sha:
                problems.append(f"документ {key}: sha256 не совпадает с записью в базе")
        if root.is_dir():
            for path in sorted(p for p in root.rglob("*") if p.is_file()):
                key = path.relative_to(root).as_posix()
                if key not in known:
                    problems.append(f"файл {key}: в базе нет записи")
        self.stdout.write(f"documents: checked={len(rows)}")

        events = 0
        for company_id in chains:
            check = audit.verify_chain(company_id)
            events += check.checked
            label = company_id or "системная"
            if check.ok:
                self.stdout.write(f"audit chain {label}: ok events={check.checked}")
            else:
                problems.append(f"цепочка аудита {label}: нарушена на записи №{check.broken_seq} ({check.reason})")

        anchor_state = "skipped"
        if opts.get("anchor"):
            try:
                data = json.loads(Path(opts["anchor"]).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise CommandError(f"Файл якоря не читается: {exc}") from exc
            found = audit_anchor.verify(data)
            problems.extend(f"якорь: {p}" for p in found)
            anchor_state = "ok" if not found else "failed"
            self.stdout.write(f"audit anchor: {anchor_state} chains={len(data.get('chains') or [])}")

        if problems:
            raise CommandError("RESTORE_VERIFY_FAILED\n" + "\n".join(f"- {p}" for p in problems))
        self.stdout.write(
            f"RESTORE_VERIFY_OK files={len(rows)} chains={len(chains)} events={events} anchor={anchor_state}")
