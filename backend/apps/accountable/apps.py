from django.apps import AppConfig


class AccountableConfig(AppConfig):
    name = "apps.accountable"
    label = "accountable"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from apps.requests import services as request_services

        from . import selectors

        request_services.register_accountable_gateway(selectors.available_for_payment, selectors.fund_outflow)
        request_services.register_close_check(selectors.close_blockers)

        from apps.treasury import hooks as treasury_hooks

        treasury_hooks.register_transfer_listener(selectors.on_transfer_event)
