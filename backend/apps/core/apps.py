from django.apps import AppConfig
from django.db.models.signals import post_migrate


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"

    def ready(self):
        from .rls import grant_app_role

        post_migrate.connect(grant_app_role, dispatch_uid="core.grant_app_role")

        _allow_test_flush()

        from django.db.models.signals import post_save

        from . import company_bootstrap
        from .models import Company

        company_bootstrap.register(company_bootstrap._ensure_settings)
        post_save.connect(company_bootstrap._on_company_saved, sender=Company, dispatch_uid="core.company_bootstrap")


def _allow_test_flush():
    """Только под pytest: очистка тестовой базы между тестами (команда flush) выставляет флаг сеанса,
    который триггер запрета TRUNCATE принимает исключительно в базе с именем test_*."""
    import sys

    if "pytest" not in sys.modules:
        return
    from django.core.management.commands import flush

    if getattr(flush.Command, "_fin_patched", False):
        return
    original = flush.Command.handle

    def handle(self, **options):
        from django.db import connections

        conn = connections[options["database"]]
        with conn.cursor() as cur:
            cur.execute("SET fin.test_flush = 'on'")
        try:
            return original(self, **options)
        finally:
            with conn.cursor() as cur:
                cur.execute("SET fin.test_flush = 'off'")

    flush.Command.handle = handle
    flush.Command._fin_patched = True
