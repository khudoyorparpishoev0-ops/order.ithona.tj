"""Внешний якорь журнала аудита: выгрузка и проверка.

    manage.py audit_anchor export --out /backup/anchors/audit-anchor-20270101.json
    manage.py audit_anchor verify --anchor /backup/anchors/audit-anchor-20270101.json

Файл якоря хранится вне сервера БД (вместе с резервными копиями). Выполнять ролью-владельцем
(--database owner в production): под ролью приложения без контекста журнал не виден.
"""
import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.audit import anchor


class Command(BaseCommand):
    help = "Выгружает внешний якорь журнала аудита или сверяет журнал с якорем."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["export", "verify"])
        parser.add_argument("--out", help="Файл для выгрузки якоря (export)")
        parser.add_argument("--anchor", help="Файл якоря для сверки (verify)")

    def handle(self, *args, **opts):
        if opts["action"] == "export":
            if not opts.get("out"):
                raise CommandError("Укажите --out")
            data = anchor.build()
            path = Path(opts["out"])
            if path.exists():
                raise CommandError(f"Файл уже существует: {path} (якоря не перезаписываются)")
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            self.stdout.write(f"AUDIT_ANCHOR_WRITTEN chains={len(data['chains'])} digest={data['digest']}")
            return
        if not opts.get("anchor"):
            raise CommandError("Укажите --anchor")
        try:
            data = json.loads(Path(opts["anchor"]).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CommandError(f"Файл якоря не читается: {exc}") from exc
        problems = anchor.verify(data)
        if problems:
            raise CommandError("Журнал аудита не согласован с якорем:\n" + "\n".join(f"- {p}" for p in problems))
        self.stdout.write(f"AUDIT_ANCHOR_OK chains={len(data['chains'])}")
