"""Очистка «осиротевших» объектов хранилища.

Файл сначала записывается в хранилище, затем создаётся запись в БД. Если транзакция запроса позже
откатилась, объект остаётся без записи. Команда находит такие объекты и (с --delete) удаляет их.

Безопасность: команда обязана видеть записи ВСЕХ компаний. Под ролью, на которую действует RLS,
записи были бы скрыты и живые файлы выглядели бы осиротевшими — поэтому такая роль отвергается.
Объекты моложе --min-age-hours не трогаются (запись может ещё не быть зафиксирована).
"""
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from apps.documents.models import StoredFile
from apps.documents.storage import get_storage


def find_orphans(using: str, min_age_seconds: float, now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    known = set(StoredFile.unscoped.using(using).values_list("storage_key", flat=True))
    return sorted(
        key for key, modified in get_storage().iter_keys()
        if key not in known and now - modified >= min_age_seconds
    )


class Command(BaseCommand):
    help = "Находит объекты хранилища без записи в БД; с --delete удаляет их."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--min-age-hours", type=float, default=24.0)
        parser.add_argument("--delete", action="store_true", help="Удалить найденное (без флага — только отчёт)")

    def handle(self, *args, **opts):
        using = opts["database"]
        with connections[using].cursor() as cur:
            cur.execute("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
            if not cur.fetchone()[0]:
                raise CommandError(
                    "Роль соединения подчиняется RLS и не видит записи всех компаний — очистка небезопасна. "
                    "Запустите под ролью обслуживания с BYPASSRLS (--database owner)."
                )
        if opts["min_age_hours"] < 1:
            raise CommandError("--min-age-hours не может быть меньше 1")
        orphans = find_orphans(using, opts["min_age_hours"] * 3600)
        storage = get_storage()
        for key in orphans:
            if opts["delete"]:
                storage.delete(key)
            self.stdout.write(("DELETED " if opts["delete"] else "ORPHAN ") + key)
        self.stdout.write(f"ORPHANS_{'DELETED' if opts['delete'] else 'FOUND'}={len(orphans)}")
