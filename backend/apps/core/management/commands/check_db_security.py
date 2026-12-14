"""Проверка перед запуском production: роль соединения без SUPERUSER/BYPASSRLS, RLS на таблицах компании."""
from django.core.management.base import BaseCommand, CommandError

from django.conf import settings
from django.db import connections

from apps.core.rls import db_role_problems, process_privilege_problems


class Command(BaseCommand):
    help = "Проверяет, что приложение соединено ролью без обхода RLS и что RLS включена на таблицах компании."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument(
            "--process", action="store_true",
            help="проверить и учётную запись процесса (обязательно для web и worker; включается автоматически)",
        )

    def handle(self, *args, **opts):
        problems = db_role_problems(opts["database"])
        if opts["process"] or settings.FIN_PROCESS_ROLE in {"web", "worker"}:
            with connections[opts["database"]].cursor() as cur:
                problems += process_privilege_problems(cur)
        if problems:
            raise CommandError("Проверка не пройдена:\n" + "\n".join(f"- {p}" for p in problems))
        self.stdout.write("DB_SECURITY_OK")
