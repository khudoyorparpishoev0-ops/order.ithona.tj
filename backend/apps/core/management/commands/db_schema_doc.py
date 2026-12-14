"""Каталог фактических таблиц для docs/DATABASE_SCHEMA.md (§9) — из моделей и каталога PostgreSQL.

    python manage.py db_schema_doc > /tmp/catalog.md

Источник истины — миграции и модели: документ подстраивается под схему, а не наоборот. Тест
`apps/core/tests/test_schema_doc.py` сверяет, что каждая таблица базы описана в документе.
"""
from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection

# Назначение таблиц, у моделей которых нет собственного описания (docstring).
PURPOSE = {
    "auth_group": "Служебная таблица Django (группы); платформой не используется — роли в `identity_user.role`.",
    "auth_permission": "Служебная таблица Django (права моделей); платформой не используется — RBAC в коде.",
    "auth_group_permissions": "Служебная связь Django групп и прав; не используется.",
    "django_content_type": "Служебный реестр типов моделей Django.",
    "django_migrations": "Журнал применённых миграций Django.",
    "django_session": "Сессии Django (cookie); состояние второго фактора и активности — в `identity_user_session`.",
    "identity_used_recovery_code": ("Реестр хешей использованных резервных кодов 2FA (D-51): использованный код "
                                    "повторно не выпускается; роль приложения — только чтение и вставка."),
    "identity_ended_session_key": ("Реестр хешей ключей завершённых сессий (D-48): ключ завершённой сессии "
                                   "повторно не используется; роль приложения — только чтение и вставка."),
    "accountable_issue": "Выдача денег сотруднику под отчёт (Дт 1100 / Кт деньги) по заявке.",
    "accountable_return": "Возврат неизрасходованного подотчёта в кассу (Дт деньги / Кт 1100).",
    "core_company": "Компания — граница изоляции данных (`company_id` + RLS во всех бизнес-таблицах).",
    "core_currency": "Справочник валют (TJS — базовая; USD активна; EUR, RUB, CNY, AED — неактивны).",
    "expenses_category": "Категории административных расходов (аналитика `expense_category_id` счёта 6010).",
    "ledger_account": "План счетов компании (канон `CLAUDE.md` §5, 1005…6090).",
    "ledger_journal_entry": ("Проводка главной книги: шапка, дата, `fact_date`, `operation_type`, идемпотентность; "
                             "неизменяема."),
    "ledger_entry_line": ("Строка проводки: счёт, дебет/кредит, валюта, сумма, сумма в TJS, курс, аналитики; "
                          "неизменяема."),
    "loans_loan": "Денежный заём (полученный): стороны, валюта, сумма, проценты; проводки — через ledger.",
    "payroll_employee": "Сотрудник для расчёта зарплаты: схема оплаты `pay_scheme`, ставки, конфиденциальность.",
    "payroll_timesheet": "Табель за период (`DRAFT`→`SUBMITTED`→`ACCEPTED`/`RETURNED`).",
    "payroll_timesheet_line": "Строка табеля: сотрудник, день/объём, проект.",
    "payroll_sheet": "Зарплатная ведомость (предварительная и окончательная, решение №83).",
    "payroll_sheet_line": "Строка ведомости: начислено, авансы, удержания, к выплате.",
    "projects_contract": "Договор с заказчиком по проекту.",
    "projects_contract_stage": "Этап договора (сумма, срок; приёмка — `receivables_work_acceptance`).",
    "projects_budget_line": "Строка бюджета проекта по статье `budget_item`.",
    "recurring_schedule": "График регулярных платежей (`DRAFT`, `APPROVED`, `SUSPENDED`, `EXPIRED`).",
    "requests_payment_request": "Финансовая заявка: три оси статусов, суммы, закрытие.",
    "requests_payment_request_item": "Позиция заявки (товар/услуга, количество, цена).",
    "treasury_money_account": ("Денежный счёт (`kind`: CEO_ON_HAND, HOME_CASH, OFFICE_CASH, BANK, TRANSIT, "
                               "ACCOUNTABLE)."),
    "treasury_transfer": "Передача денег между счетами через 1040 с подтверждением получателя.",
    "treasury_reservation_event": "История изменений резерва (создание, уменьшение, освобождение, восстановление).",
    "treasury_cash_reconciliation": "Сверка кассы: расчётный и фактический остаток, расхождение (без автоисправления).",
    "treasury_fx_exchange": "Обмен валют: две ноги, фактический курс, курсовая разница.",
}


def _q(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchall()


class Command(BaseCommand):
    help = "Печатает Markdown-каталог фактических таблиц (назначение, связи, ограничения, индексы, RLS, права)."

    def handle(self, *args, **opts):
        app_role = settings.DB_APP_ROLE
        models = {m._meta.db_table: m for m in apps.get_models(include_auto_created=True)}
        out = []
        with connection.cursor() as cur:
            tables = [r[0] for r in _q(cur, "SELECT c.relname FROM pg_class c JOIN pg_namespace n "
                                             "ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='r' "
                                             "ORDER BY 1")]
            out.append(f"Всего таблиц: **{len(tables)}**.\n")
            for t in tables:
                model = models.get(t)
                doc = (model.__doc__ or "").strip() if model else ""
                if not doc or (model and doc.startswith(model.__name__ + "(")):
                    doc = PURPOSE.get(t, "—")
                purpose = " ".join(doc.split("\n\n")[0].split())
                rls, force = _q(cur, "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname=%s "
                                     "AND relnamespace='public'::regnamespace", [t])[0]
                cols = {r[0] for r in _q(cur, "SELECT column_name FROM information_schema.columns WHERE table_schema="
                                              "'public' AND table_name=%s", [t])}
                fks = _q(cur, "SELECT a.attname, cf.relname FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid "
                              "JOIN pg_class cf ON cf.oid=k.confrelid JOIN pg_attribute a ON a.attrelid=k.conrelid "
                              "AND a.attnum=k.conkey[1] WHERE k.contype='f' AND c.relname=%s ORDER BY 1", [t])
                cons = _q(cur, "SELECT k.contype, pg_get_constraintdef(k.oid) FROM pg_constraint k JOIN pg_class c "
                               "ON c.oid=k.conrelid WHERE c.relname=%s AND k.contype IN ('u','c','x') "
                               "ORDER BY 1, 2", [t])
                idx = _q(cur, "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname='public' AND tablename=%s "
                              "ORDER BY 1", [t])
                pol = _q(cur, "SELECT policyname, cmd FROM pg_policies WHERE schemaname='public' AND tablename=%s "
                              "ORDER BY 1", [t])
                trg = _q(cur, "SELECT DISTINCT trigger_name FROM information_schema.triggers WHERE "
                              "event_object_schema='public' AND event_object_table=%s ORDER BY 1", [t])
                privs = [p for p in ("SELECT", "INSERT", "UPDATE", "DELETE")
                         if _q(cur, "SELECT has_table_privilege(%s, %s, %s)", [app_role, f"public.{t}", p])[0][0]]
                out.append(f"#### `{t}`\n")
                out.append(f"- Назначение: {purpose}")
                if model:
                    out.append(f"- Модель: `{model._meta.app_label}.{model.__name__}`")
                out.append("- Связи: " + (", ".join(f"`{c}` → `{ref}`" for c, ref in fks) if fks else "нет"))
                if cons:
                    kinds = {"u": "UNIQUE", "c": "CHECK", "x": "EXCLUDE"}
                    out.append("- Ограничения: " + "; ".join(f"{kinds[k]} `{d[:140]}`" for k, d in cons))
                extra = [n for n, d in idx if not d.startswith("CREATE UNIQUE INDEX " + t + "_pkey")
                         and not n.endswith("_pkey")]
                out.append(f"- Индексы: {len(idx)}" + (" (" + ", ".join(f"`{n}`" for n in extra[:12])
                                                        + (" …" if len(extra) > 12 else "") + ")" if extra else ""))
                scope = "по компании (`company_id`)" if "company_id" in cols else "без `company_id`"
                out.append(f"- Изоляция: {scope}; RLS {'включена' if rls else 'выключена'}"
                           f"{', FORCE' if force else ''}; политики: "
                           + (", ".join(f"`{n}` ({c})" for n, c in pol) if pol else "нет"))
                out.append(f"- Права `{app_role}`: " + (", ".join(privs) if privs else "нет"))
                if trg:
                    out.append("- Триггеры: " + ", ".join(f"`{n}`" for n, in trg))
                out.append("")
        self.stdout.write("\n".join(out))
