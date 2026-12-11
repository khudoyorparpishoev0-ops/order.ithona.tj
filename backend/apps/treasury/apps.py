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
