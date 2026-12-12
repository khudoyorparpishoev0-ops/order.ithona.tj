# Интерфейсы фундамента для модулей (AGENT-01)

Точные сигнатуры по состоянию ветки `agent/01-architecture-security`. Источник истины — код; документ обновляется вместе с ним.

## 1. Права и ответы

- Ресурс, закрытый для роли, отвечает **404** (тело как у несуществующего): `identity.permissions.HasRole(*roles)`, `IsCEO`, `core.api_helpers.roles_or_404(*roles)`, `method_roles({"GET": (...), ...})`. Попытка пишется в аудит (`security.access_denied`) — исключение `core.hidden.HiddenFromRole`.
- Нет полноценной сессии (нет входа, не пройден второй фактор, не сменён временный пароль) — **403**.
- Свежий второй фактор: `permission_classes = [IsCEO, RequiresFreshMFA]` → 403 с кодом `mfa_step_up_required` / `recovery_cooldown`.
- Сервис, проверяющий роль сам, поднимает `core.hidden.HiddenFromRole()`.

## 2. Профиль и пользователи (изменение контракта)

`GET /auth/me`, ответ входа и `GET /users*` отдают поле **`requires_credential_change`** (bool) вместо `must_change_password`. Причина: ответ профиля не содержит слова `password`. Имя поля модели не менялось.

## 3. Деньги в API

- Рендерер по умолчанию — `apps.core.renderers.MoneySafeJSONRenderer`: любой `Decimal` (в том числе в ответе, собранном вручную) уходит строкой. `float` в ответах не появляется.
- Тест-страж `apps/core/tests/test_no_float_in_api.py` запрещает `FloatField` и `coerce_to_string=False` в сериализаторах всех модулей.

## 4. Курсы и настройки компании

```python
core.selectors.get_rate(company_id, currency: str, on_date: date) -> Decimal
#   последний курс с rate_date <= on_date; базовая валюта → Decimal("1");
#   курса нет → DomainError("fx_rate_missing", status=422)
core.selectors.get_settings(company_id) -> CompanySettings
core.services.update_company_settings(actor, changes: dict) -> CompanySettings   # только CEO, аудит «было → стало»
```

`CompanySettings`: `accountant_self_close_limit`, `cash_day_close_time`, `transfer_confirm_hours`, `accountable_report_days`, `budget_warn_threshold_pct`, **`fx_exchange_limit_per_operation`**, **`fx_exchange_limit_per_day`** (TJS-эквивалент, `NULL` — «не задано»). Что означает «не задано» для обмена, фундамент не решает — это финансовое правило (вопрос директору, до решения — строгий вариант на стороне `treasury`).

API: `GET /api/v1/settings/company` (CEO), `PATCH /api/v1/settings/company` (CEO + свежий второй фактор). Остальным ролям — 404.

## 5. Документы

```python
documents.selectors.document_info(user, document_id) -> DocumentInfo      # NotFound, если нет или закрыт
documents.selectors.file_info(user, file_id) -> FileInfo                  # NotFound, если нет или закрыт
documents.selectors.system_document_info(document_id) -> DocumentInfo | None
#   без проверки прав пользователя — только после проверки прав на объект-владельца
documents.selectors.documents_with_hash(sha256, *, exclude_document_id=None) -> list[UUID]
```

`DocumentInfo`: `id, doc_type, number, doc_date, received_on, confirms_receipt, supplier_id, currency, total_amount, content_hash, verification_status (REGISTERED/VERIFIED/REJECTED), verified_by_id, verified_at, is_confidential, uploaded_by_id, files: tuple[FileInfo]`.
`FileInfo`: `id, sha256, size, mime, original_name, av_status, is_confidential, is_locked, document_id, owner_type, owner_id, uploaded_by_id`.

Контрольная сумма, результат антивирусной проверки и статус проверки берутся только отсюда; значения от клиента не принимаются.

Доступ к файлу тем, кто видит заявку, — регистрация в `AppConfig.ready()` модуля-владельца:

```python
from apps.documents import access
access.register("payment_request", can_view=lambda user, owner_id: ..., can_attach=lambda user, owner_id: ...)
```

Файл виден, если виден его владелец (`owner_type/owner_id`) или цель любого распределения его документа (`DocumentAllocation.target_type/target_id`). Конфиденциальное видит только CEO.

Запись — `documents.services`: `upload`, `register_document`, `mark_verified(document, *, verified_by, received_on=None)`, `mark_rejected`, `allocate`, `deallocate`, `allocated_total`, `unallocated`, `similar_documents`, `lock_files`.

## 6. Обслуживание

- `manage.py cleanup_orphan_files [--min-age-hours 24] [--delete] [--database owner]` — объекты хранилища без записи в БД. Работает только под ролью, не подчинённой RLS; без `--delete` — отчёт.
- `manage.py check_db_security` — роль соединения и RLS, включая таблицы `identity_*`.
- `infra/security/secret_scan.sh` — поиск секретов в отслеживаемых файлах (в CI — задание `security`).

## Дополнения (пакет 4)

### Защита таблиц на уровне БД — `apps.core.rls`

- `register_no_delete(*tables)` — вызывается в `AppConfig.ready()` модуля-владельца для таблиц, строки которых приложение никогда не удаляет. После миграций (`post_migrate`) у роли приложения отзывается `DELETE`, а на таблицу ставится запрет `TRUNCATE`. Пример для дефекта D-16:

  ```python
  # apps/ledger/apps.py, ready():
  from apps.core.rls import register_no_delete
  register_no_delete("ledger_journal_entry", "ledger_account", "ledger_fiscal_period", "ledger_opening_source")
  # apps/treasury/apps.py, ready():
  register_no_delete("treasury_transfer", "treasury_reservation", "treasury_money_account",
                     "treasury_money_account_balance")
  ```

- `forbid_truncate_sql(table) -> (sql, reverse_sql)` — триггер уровня оператора `BEFORE TRUNCATE`; действует и для владельца таблиц (D-14). Вызывать вручную не нужно: `post_migrate` ставит его на все таблицы с триггером `<таблица>_immutable` и на таблицы из `register_no_delete`. Единственное исключение — очистка тестовой базы: имя базы `test_*` **и** флаг сеанса `fin.test_flush`, который выставляет только команда `flush` под pytest.
- Тесты с `transaction=True` по-прежнему обязаны указывать `serialized_rollback=True`.

### Документы — `apps.documents.selectors`

- `content_registered(sha256, *, exclude_document_id=None) -> bool` — содержимое уже зарегистрировано как документ компании.
- `files_of_document(document_id) -> tuple[FileInfo, ...]` — файлы документа с серверными `sha256` и `av_status`; для сервисов, уже проверивших права на объект-владелец.
- Тестовая фикстура `documents/tests/conftest.py` больше не снимает чужие регистрации `documents.access` (в том числе `payment_request`): восстанавливает реестр в состояние до теста.

### Настройки

- `settings.BACKUP_DIR` (переменная окружения `BACKUP_DIR`) — каталог копий `infra/backup/backup.sh`; пусто — копий на узле нет. В production compose том подключён только на чтение в `/backups`.
- `settings.MFA_ENCRYPTION_KEYS_OLD` — прежние ключи 2FA на время ротации; команда `manage.py rotate_mfa_key [--apply]`.

### Прогон тестов под ролью приложения

`TEST_AS_APP_ROLE=1 pytest -q` — каждый HTTP-запрос теста целиком выполняется пользователем сеанса `fin_app` (без SUPERUSER и BYPASSRLS), как при `DB_APP_ROLE_LOGIN=1`. Подготовка данных в теле теста и прямые вызовы сервисов остаются под владельцем схемы.

## Строгий режим тестов под ролью приложения (`TEST_AS_APP_ROLE=2`)

`TEST_AS_APP_ROLE=2 pytest -q` — под `fin_app` (без `SUPERUSER`/`BYPASSRLS`) выполняется **всё тело теста**: прямые вызовы сервисов, ORM и сырой SQL, а не только HTTP-запросы (режим `1`). Реализация — целиком в `backend/conftest.py`, чужие тесты не правились.

- Под владельцем остаются только фикстуры и то, что обёрнуто в `conftest.as_owner()` (`make_company`, `make_user`, `client_for`, `enroll_totp`).
- Явный Python-контекст (`company_context`) зеркалируется в контекст БД (`app.company_id`, `app.user_id`, `app.role`).
- Без явного контекста тело теста работает как доверенный серверный код в компании фикстуры `company` с ролью CEO — аналог `rls_context`, в котором в приложении выполняется любая команда. Контекст по умолчанию ставится только при пустом контексте БД; явный `SET`/`rls_context` теста он не перебивает.
- На время HTTP-запроса контекст тела теста сбрасывается: запрос устанавливает свой сам, как в production.

Ограничения режима: дополнительные соединения, которые тест открывает сам (конкурентные тесты на отдельных соединениях), идут под владельцем; роль по умолчанию CEO означает, что конфиденциальность по ролям в прямых вызовах сервисов проверяется только там, где тест задаёт роль явно.

Чтобы тест проходил в строгом режиме: данные чужой компании и действия владельца (DDL, отключение триггеров, служебные команды) — в фикстуре или в `with as_owner():`.
