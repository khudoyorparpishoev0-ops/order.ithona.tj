from django.apps import AppConfig


class PayrollConfig(AppConfig):
    name = "apps.payroll"
    label = "payroll"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from apps.ledger import hooks as ledger_hooks
        from apps.projects import services as project_services

        from . import selectors

        # Начисленная производственная зарплата (5020) занимает статью бюджета LABOR (решение директора №8).
        project_services.register_extra_occupancy_provider(selectors.labor_occupancy)
        # Проводки зарплаты меняют ведомость и аванс: сторнируются только выплата и начисление целиком,
        # вместе с пересчётом ведомости обработчиком владельца в той же транзакции.
        ledger_hooks.register_reversal_guard(selectors.reversal_guard)
        # WORKFLOWS §9.1: «Ведомости за период утверждены» — предупреждение в чек-листе закрытия.
        ledger_hooks.register_close_check(selectors.period_close_issues)
        from apps.adjustments import hooks as adjustment_hooks

        from . import services

        adjustment_hooks.register_reversal_handler(
            "payroll_sheet",
            before=lambda *, company_id, actor_id, adjustment, entry: services.before_entry_reversal(
                entry, adjustment),
            after=lambda *, company_id, actor_id, adjustment, entry, reversal, correction:
                services.after_entry_reversal(entry, reversal, adjustment))
        # №84: удержание долга по подотчёту сторнируется корректировкой с восстановлением долга и «к выплате».
        adjustment_hooks.register_reversal_handler(
            "payroll_withholding",
            before=lambda *, company_id, actor_id, adjustment, entry: services.before_entry_reversal(
                entry, adjustment),
            after=lambda *, company_id, actor_id, adjustment, entry, reversal, correction:
                services.after_entry_reversal(entry, reversal, adjustment))
