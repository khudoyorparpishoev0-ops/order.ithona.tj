from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    name = "apps.notifications"
    label = "notifications"
    verbose_name = "Уведомления: внутренние и Telegram (каркас)"

    def ready(self):
        from apps.audit import hooks as audit_hooks
        from apps.treasury import hooks as treasury_hooks

        from . import listeners

        audit_hooks.register_listener(listeners.on_audit_event, uid="notifications.audit")
        treasury_hooks.register_transfer_listener(listeners.on_transfer_event)
