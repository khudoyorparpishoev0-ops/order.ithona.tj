from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    name = "apps.notifications"
    label = "notifications"
    verbose_name = "Уведомления: внутренние и Telegram (каркас)"

    def ready(self):
        from django.db.models.signals import post_save

        from apps.audit.models import AuditEvent
        from apps.treasury import hooks as treasury_hooks

        from . import listeners

        post_save.connect(listeners.on_audit_event, sender=AuditEvent, dispatch_uid="notifications.audit")
        treasury_hooks.register_transfer_listener(listeners.on_transfer_event)
