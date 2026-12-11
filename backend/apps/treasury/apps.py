from django.apps import AppConfig


class TreasuryConfig(AppConfig):
    name = "apps.treasury"
    label = "treasury"
    verbose_name = "Казначейство: счета, передачи, резервы, обмен, сверка"

    def ready(self):
        from apps.ledger import hooks

        from .balances import apply_money_lines, lock_accounts

        hooks.register_lock_hook(lock_accounts)
        hooks.register_money_hook(apply_money_lines)

        from .services import close_checks, reversal_guard

        hooks.register_reversal_guard(reversal_guard)
        hooks.register_close_check(close_checks)

        from .fx import fx_close_checks, revalue_on_close

        hooks.register_close_check(fx_close_checks)
        hooks.register_close_action(revalue_on_close)
