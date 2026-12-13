"""Первичная настройка: компания, её справочники и единственный генеральный директор.

Запускается один раз на сервере под ролью-ВЛАДЕЛЬЦЕМ схемы (не под ролью приложения):

    DB_APP_USER=$DB_USER DB_APP_PASSWORD=$DB_PASSWORD \
        python manage.py bootstrap_company --name "ООО «…»" --ceo-email director@example.org

Других учётных записей команда не создаёт. Если в компании уже есть активный директор — отказ.
Временный пароль показывается один раз в выводе команды; в журнал и аудит не попадает. При первом
входе директор обязан сменить пароль и привязать второй фактор.
"""
import secrets

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import connection, transaction

from apps.audit import services as audit
from apps.core import company_bootstrap
from apps.core.context import company_context
from apps.core.models import Company, CompanySettings


class Command(BaseCommand):
    help = "Создаёт компанию, её справочники и единственного генерального директора (один раз, владельцем БД)."

    def add_arguments(self, parser):
        parser.add_argument("--name", help="Полное название новой компании")
        parser.add_argument("--short-name", default="")
        parser.add_argument("--company-id", help="Существующая компания без активного директора (вместо --name)")
        parser.add_argument("--ceo-email", required=True)
        parser.add_argument("--ceo-name", default="")

    def handle(self, *args, **opts):
        from apps.identity import backends
        from apps.identity.models import Role, User

        self._require_owner()
        email = opts["ceo_email"].strip().lower()
        try:
            validate_email(email)
        except Exception as exc:  # noqa: BLE001
            raise CommandError("Некорректный адрес директора") from exc
        if bool(opts.get("name")) == bool(opts.get("company_id")):
            raise CommandError("Укажите ровно одно из: --name (новая компания) или --company-id (существующая)")

        temp_password = secrets.token_urlsafe(18)
        with transaction.atomic():
            if opts.get("company_id"):
                company = Company.objects.filter(pk=opts["company_id"]).first()
                if company is None:
                    raise CommandError("Компания не найдена")
                created = False
            else:
                name = opts["name"].strip()
                if not name:
                    raise CommandError("Пустое название компании")
                if Company.objects.filter(name=name).exists():
                    raise CommandError("Компания с таким названием уже есть: используйте --company-id")
                # D-37: контекст компании выставляется ДО сохранения — сигнал создаёт справочники (план счетов,
                # настройки) в том же контексте, и команда не полагается на обход RLS суперпользователем
                # (по infra/db/init.sql владелец схемы — NOSUPERUSER). id (UUID v7) известен до INSERT.
                company = Company(name=name, short_name=opts["short_name"])
                created = True

            with connection.cursor() as cur:
                cur.execute(
                    "SELECT set_config('app.company_id', %s, true), set_config('app.user_id', '', true), "
                    "set_config('app.role', 'CEO', true)", [str(company.pk)],
                )
            if created:
                with company_context(company.pk, None, "SYSTEM"):
                    company.save(force_insert=True)  # сигнал → справочники
                with connection.cursor() as cur:  # контекст — снова директорский (сигнал мог сбросить)
                    cur.execute("SELECT set_config('app.company_id', %s, true), "
                                "set_config('app.role', 'CEO', true)", [str(company.pk)])
            with company_context(company.pk, None, "SYSTEM"):
                if User.objects.filter(company=company, role=Role.CEO, is_active=True).exists():
                    raise CommandError("В компании уже есть активный генеральный директор — команда ничего не меняет")
                if backends.find_by_email(email) is not None:
                    raise CommandError("Пользователь с таким адресом уже существует")
                if not created:
                    company_bootstrap.run(company.pk)  # идемпотентно: справочники модулей
                    with connection.cursor() as cur:
                        cur.execute("SELECT set_config('app.company_id', %s, true), "
                                    "set_config('app.role', 'CEO', true)", [str(company.pk)])
                cs, _ = CompanySettings.unscoped.get_or_create(company=company)
                ceo = User.objects.create_user(
                    email, temp_password, company=company, role=Role.CEO, full_name=opts["ceo_name"],
                    must_change_password=True,
                )
                audit.record(
                    "company.bootstrapped", company_id=company.pk, actor_role="SYSTEM", object_type="company",
                    object_id=company.pk,
                    data={"company_created": created, "ceo_id": str(ceo.pk), "ceo_email": email,
                          "accountant_self_close_limit": str(cs.accountant_self_close_limit)},
                )
            with connection.cursor() as cur:
                cur.execute("SELECT set_config('app.company_id', '', true), set_config('app.role', '', true)")

        self.stdout.write(f"Компания: {company.name} ({company.pk})")
        self.stdout.write(f"Генеральный директор: {email}")
        self.stdout.write(f"Временный пароль (показывается один раз): {temp_password}")
        self.stdout.write("При первом входе обязательны смена пароля и привязка второго фактора.")

    @staticmethod
    def _require_owner():
        with connection.cursor() as cur:
            cur.execute("SELECT session_user, current_user, "
                        "has_table_privilege(current_user, 'core_company', 'INSERT')")
            session_user, current_user, can_insert = cur.fetchone()
        app_role = settings.DB_APP_ROLE
        if app_role in (session_user, current_user) or not can_insert:
            raise CommandError(
                "Команда выполняется только ролью-владельцем схемы, не ролью приложения. "
                "Запустите с DB_APP_USER/DB_APP_PASSWORD владельца (см. docs/DEPLOYMENT_GUIDE.md)."
            )
