from django.apps import AppConfig


class LoansConfig(AppConfig):
    name = "apps.loans"
    label = "loans"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from apps.ledger import hooks as ledger_hooks

        from . import selectors

        ledger_hooks.register_reversal_guard(selectors.reversal_guard)
        # WORKFLOWS §9.1: «Начислены проценты по займам» — предупреждение в чек-листе закрытия.
        ledger_hooks.register_close_check(selectors.period_close_issues)
