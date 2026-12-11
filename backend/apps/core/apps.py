from django.apps import AppConfig
from django.db.models.signals import post_migrate


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"

    def ready(self):
        from .rls import grant_app_role

        post_migrate.connect(grant_app_role, dispatch_uid="core.grant_app_role")

        from django.db.models.signals import post_save

        from . import company_bootstrap
        from .models import Company

        company_bootstrap.register(company_bootstrap._ensure_settings)
        post_save.connect(company_bootstrap._on_company_saved, sender=Company, dispatch_uid="core.company_bootstrap")
