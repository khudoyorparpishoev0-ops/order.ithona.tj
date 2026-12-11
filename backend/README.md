# Backend IT-HONA FINANCE

Django 5.2 + DRF, PostgreSQL 16. Модульный монолит: `apps/<module>` подключаются автоматически
(настройки и маршруты общие файлы не требуют правки).

## Как запустить тесты

```bash
cd backend
TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q            # все тесты
TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q apps/core   # один модуль
/home/user/.venvs/fin/bin/ruff check .
/home/user/.venvs/fin/bin/python manage.py makemigrations --check --dry-run
```

`TEST_DB_SUFFIX` задаёт имя тестовой базы (`test_fin_<suffix>`), чтобы параллельные прогоны не мешали друг другу.
Нужны локальный PostgreSQL (`127.0.0.1:5432`, роль `fin_owner`) и роль приложения `fin_app` — см. `infra/db/init.sql`.

## Опорные элементы для модулей

| Что | Где |
|---|---|
| `UUIDModel`, `CompanyScopedModel`, `Company`, `Currency`, `FxRate`, `CompanySettings` | `apps.core.models` |
| `MoneyField`, `RateField`, `QuantityField` | `apps.core.fields` |
| Контекст запроса: `company_context`, `current_company_id`, `current_user_id`, `current_role` | `apps.core.context` |
| Транзакция с контекстом БД и ролью приложения: `rls_context` | `apps.core.rls` |
| RLS и неизменяемость в миграциях: `enable_rls`, `ceo_only_policy_sql`, `forbid_mutation_sql` | `apps.core.rls` |
| Нумератор документов: `next_number(key, year)` | `apps.core.numbering` |
| Время Душанбе: `business_today`, `business_date`, `day_bounds_utc` | `apps.core.timeutils` |
| Ошибка с кодом: `DomainError(code, message, status)` | `apps.core.api_errors` |
| Права: `FullSession`, `IsCEO`, `HasRole(...)`; по умолчанию всё запрещено | `apps.identity.permissions` |
| Журнал аудита: `audit.record(action, ...)`, `verify_chain(company_id)` | `apps.audit.services` |
| Фикстуры: `company`, `other_company`, `users`, `ceo`, `other_ceo`, `company_ctx`, `api_client_for`, `anon_client` | `conftest.py` |

Менеджер `Model.objects` у моделей компании закрыт по умолчанию: без контекста компании возвращает пустой набор.
`Model.unscoped` — без фильтра приложения (RLS в базе продолжает действовать).
