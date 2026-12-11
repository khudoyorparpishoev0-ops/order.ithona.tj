from django.apps import AppConfig
from django.db.models.signals import post_migrate


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"

    def ready(self):
        from .rls import grant_app_role

        post_migrate.connect(grant_app_role, dispatch_uid="core.grant_app_role")
