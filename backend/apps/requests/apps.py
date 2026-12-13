from django.apps import AppConfig


class RequestsConfig(AppConfig):
    name = "apps.requests"
    label = "requests"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from apps.projects import services as project_services

        from . import selectors, services

        # Решение директора №28: занятость бюджета считает модуль заявок.
        project_services.register_occupancy_provider(selectors.budget_occupancy, permanent=True)
        # Карточка проекта (канон §9.5): расходы и резервы по статьям — из заявок.
        project_services.register_finance_rows_provider(selectors.project_finance_by_item)
        # Права на файлы заявки = права на заявку (модуль documents).
        services.ensure_document_access()
        from apps.ledger import hooks as ledger_hooks

        ledger_hooks.register_close_check(selectors.period_close_issues)
        # Запрет остаётся только для того, что не сторнируется отдельно (зачёт аванса) и для закрытых заявок;
        # оплата, возврат поставщика и признание расхода сторнируются корректировкой вместе с пересчётом заявки.
        ledger_hooks.register_reversal_guard(selectors.reversal_guard)
        from apps.adjustments import hooks as adjustment_hooks

        adjustment_hooks.register_reversal_handler(
            "payment_request",
            before=lambda *, company_id, actor_id, adjustment, entry: services.before_entry_reversal(
                entry, adjustment),
            after=lambda *, company_id, actor_id, adjustment, entry, reversal, correction:
                services.after_entry_reversal(entry, reversal, adjustment))
