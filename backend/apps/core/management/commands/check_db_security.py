"""Проверка перед запуском production: роль соединения без SUPERUSER/BYPASSRLS, RLS на таблицах компании."""
from django.core.management.base import BaseCommand, CommandError

from apps.core.rls import db_role_problems


class Command(BaseCommand):
    help = "Проверяет, что приложение соединено ролью без обхода RLS и что RLS включена на таблицах компании."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")

    def handle(self, *args, **opts):
        problems = db_role_problems(opts["database"])
        if problems:
            raise CommandError("Проверка не пройдена:\n" + "\n".join(f"- {p}" for p in problems))
        self.stdout.write("DB_SECURITY_OK")
