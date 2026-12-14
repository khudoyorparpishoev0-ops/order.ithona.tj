"""Засев синтетической демонстрационной компании (только DEVELOPMENT/STAGING; при FIN_ENV=production — отказ).

    FIN_ENV=staging python manage.py seed_demo

Запускается ролью-владельцем схемы (как bootstrap_company). Временные пароли демо-пользователей выводятся
один раз; при первом входе пароль нужно сменить и привязать второй фактор. Все данные вымышленные.
"""
from django.core.management.base import BaseCommand, CommandError

from apps.requests import demo_seed


class Command(BaseCommand):
    help = "Создаёт синтетическую демо-компанию и вторую компанию для проверки изоляции (не для PRODUCTION)."

    def handle(self, *args, **opts):
        try:
            result = demo_seed.seed()
        except demo_seed.SeedRefused as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"SEED_DEMO_OK env={demo_seed.current_env()} companies={','.join(result['companies'])}")
        for email, password in result["passwords"].items():
            self.stdout.write(f"  {email}  временный пароль: {password}")
        if not result["passwords"]:
            self.stdout.write("  пользователи уже существовали — пароли не менялись")
