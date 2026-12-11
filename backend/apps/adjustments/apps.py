from django.apps import AppConfig


class AdjustmentsConfig(AppConfig):
    name = "apps.adjustments"
    label = "adjustments"
    verbose_name = "Финансовые корректировки: запрос, утверждение директором, сторно"

    def ready(self):
        from apps.ledger import hooks

        from .services import close_check, validate_adjustment

        hooks.register_adjustment_validator(validate_adjustment)
        hooks.register_close_check(close_check)
