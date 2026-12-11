from django.apps import AppConfig


class RequestsConfig(AppConfig):
    name = "apps.requests"
    label = "requests"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from apps.projects import services as project_services

        from . import selectors, services

        # Решение директора №28: занятость бюджета считает модуль заявок.
        project_services.register_occupancy_provider(selectors.budget_occupancy)
        # Права на файлы заявки = права на заявку (модуль documents).
        services.ensure_document_access()
