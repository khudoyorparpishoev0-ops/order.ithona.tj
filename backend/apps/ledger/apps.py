from django.apps import AppConfig


class LedgerConfig(AppConfig):
    name = "apps.ledger"
    label = "ledger"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.db.models.signals import post_save

        from apps.core.models import Company

        from .chart import seed_chart_on_company_created

        post_save.connect(seed_chart_on_company_created, sender=Company, dispatch_uid="ledger_seed_chart")

        from . import hooks
        from .services import year_close_reversal_guard

        hooks.register_reversal_guard(year_close_reversal_guard)
