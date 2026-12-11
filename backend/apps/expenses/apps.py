from django.apps import AppConfig


class ExpensesConfig(AppConfig):
    name = "apps.expenses"
    label = "expenses"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from apps.core import company_bootstrap

        from .services import seed_defaults

        # Категории расходов и матрица обязательных документов создаются вместе с компанией.
        company_bootstrap.register(seed_defaults)
