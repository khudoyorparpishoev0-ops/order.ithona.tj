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

### Пометка `db_owner` и правила строгого режима (пакет 6)

- `@pytest.mark.db_owner("причина")` — тест целиком выполняется под владельцем схемы и в строгом режиме не переключается на `fin_app`. Только для тестов, которые по смыслу проверяют действия владельца БД (неизменяемость «даже для владельца», DDL, служебные команды владельца). Причина обязательна.
- `with as_owner():` — точечно: подготовка или чтение данных **другой** компании, строк без компании (`company IS NULL`), отключение триггеров.
- Явный `rls_context(...)`/`company_context(...)` теста больше не перебивается контекстом по умолчанию: внутри `rls_context(None)` контекст БД действительно пуст.
- Тесты `core`, `identity`, `audit`, `documents` приведены к строгому режиму и проходят в нём полностью.

**Курсы валют (`core_fx_rate`), разбор 3 падений.** Дефекта политики нет: тесты вставляли курс **чужой** компании из тела теста, RLS это отклоняла. Запись курса своей компании под `fin_app` проходит. Политика `core_fx_rate` — изоляция по компании; ограничение «курс вводит только CEO» проверяется на уровне API (`IsCEO`), а не RLS — роль в политику не включена.

**Оставшиеся падения строгого режима в чужих модулях** (прогон 12.12.2026: 18 упало, 546 пройдено, 1 пропущен). Во всех случаях БД отказала роли приложения — дефектов защиты нет; правит владелец модуля.

| Тест | Причина | Что сделать |
|---|---|---|
| `apps/ledger/tests/test_ledger.py::test_l03_posted_entry_immutable_even_for_table_owner` (7 параметров) | тест утверждает, что он не `fin_app` — проверяет триггер под владельцем | `@pytest.mark.db_owner("проверка триггера неизменяемости под владельцем таблицы")` |
| `apps/ledger/tests/test_ledger.py::test_l04_key_is_scoped_to_company` | проводка во второй компании из тела теста: «Счёт 6010 не найден» (план счетов чужой компании не виден) | создание второй компании и проводку в ней — в `with as_owner():` (или вторую компанию в фикстуру, а проводку — в `rls_context(other.pk, …)`) |
| `apps/ledger/tests/test_ledger.py::test_l10_rls_isolates_companies` | то же | то же; сами проверки изоляции оставить под `fin_app` |
| `apps/ledger/tests/test_ledger_property.py::test_l07_ledger_always_balanced` | то же: проводки в компании, отличной от контекста по умолчанию | проводки выполнять в `rls_context(<компания теста>.pk, …)` либо компанию брать из фикстуры `company` |
| `apps/counterparties/tests/test_counterparties.py::test_other_company_is_invisible` | вставка `counterparties_supplier` чужой компании из тела теста | подготовку чужой компании — в `with as_owner():` |
| `apps/counterparties/tests/test_counterparties.py::test_rls_under_app_role` | то же | то же |
| `apps/expenses/tests/test_expenses.py::test_seed_is_per_company` | читает категории второй компании без её контекста (0 вместо 24) | чтение — в `rls_context(other.pk, …)` или `as_owner()` |
| `apps/expenses/tests/test_expenses.py::test_other_company_isolation` | читает `ExpenseCategory` чужой компании | подготовку/чтение чужой компании — в `as_owner()` |
| `apps/projects/tests/test_projects.py::test_create_project_with_foreign_customer_rejected` | вставка `counterparties_customer` чужой компании | в `as_owner()` |
| `apps/projects/tests/test_projects.py::test_other_company_isolation` | вставка `projects_project` чужой компании | в `as_owner()` |
| `apps/projects/tests/test_projects.py::test_rls_under_app_role` | то же | то же |
| `apps/requests/tests/test_documents_integration.py::test_document_requires_file_and_rejects_foreign_or_missing_files` | создаёт пользователя чужой компании (`identity_user`) из тела теста | `make_company`/`make_user` уже работают под владельцем — использовать их, либо обернуть прямое создание в `as_owner()` |

### Новые маршруты чтения для интерфейса директора (пакет 6)

Все — только `CEO`; остальным ролям `404` с тем же телом, что и для несуществующего ресурса. AGENT-05: добавить в `tests/security/rbac_matrix.py`.

| Маршрут | Ответ |
|---|---|
| `GET /api/v1/audit/events?action=&object_type=&object_id=&actor_id=&date_from=&date_to=&limit=&offset=` | `{count, limit, offset, results:[{id, seq, created_at, actor_id, actor_role, action, object_type, object_id, data, ip}]}`; `action` — по префиксу; даты — дни `Asia/Dushanbe`; `limit` ≤ 200; в `data` значения ключей, похожих на секреты (пароль, токен, код, ключ, хеш), заменены на `***`; хеши цепочки не отдаются |
| `GET /api/v1/audit/integrity` | `{ok, checked, broken_seq, checked_at}` — пересчёт цепочки своей компании |
| `GET /api/v1/users/{id}/login-attempts` | последние 200 попыток входа пользователя своей компании; чужой пользователь — `404` |
| `GET /api/v1/currencies` | `[{code, name, is_active, is_base}]` |
| `GET /api/v1/backups/status` (`?verify=1` — пересчитать контрольные суммы) | `{configured, count, latest:{name, created_at, age_hours, database, documents_count, files:[{name,size}], verified, problems}}` — из манифеста последней копии в `BACKUP_DIR`; путей сервера нет. Если каталог копий backend-контейнеру не смонтирован — `configured: false` |

Служебные команды: `manage.py bootstrap_company` (первичная настройка, `DEPLOYMENT_GUIDE.md` п. 4.1), `manage.py verify_restore` (сверка восстановленной копии, `BACKUP_RESTORE_GUIDE.md` п. 0.4).

## Дополнения (пакет 7)

**Пользователи по роли — `apps.identity.selectors`** (без секретов; вызывать в контексте компании):
`active_user_ids_by_role(company_id, roles) -> list[UUID]`, `active_ceo_id(company_id) -> UUID | None`,
`users_brief(company_id, user_ids) -> {id: {id, full_name, role, language, is_active}}`.
AGENT-04: заменить прямой запрос к модели пользователя в `notifications.services.role_user_ids`.

**Слушатели событий аудита — `apps.audit.hooks`**: `register_listener(fn, uid="…")` в `AppConfig.ready()`; `fn(event)` вызывается после сохранения события в транзакции команды, в собственной точке сохранения; ошибка слушателя пишется в лог и команду не прерывает. Регистрация идемпотентна по `uid`.
AGENT-04: заменить `post_save.connect(listeners.on_audit_event, sender=AuditEvent, …)` на `hooks.register_listener(lambda ev: listeners.on_audit_event(AuditEvent, ev, True), uid="notifications.audit")` (или изменить подпись слушателя на `fn(event)`). `post_save` продолжает работать, пока переход не сделан.

**Настройки**: `NOTIFY_TELEGRAM_ENABLED` (по умолчанию выключено), `PLATFORM_URL` — в `config/settings.py` и `backend/.env.example`. Каталог копий подключён в backend-контейнер только на чтение (`/backups`, переменная хоста `BACKUP_HOST_DIR`) в обоих compose-файлах.

**Второй слой «только CEO» в БД** (`SECURITY_POLICY.md` §16e): запись курса (`core_fx_rate`) и настроек компании под ролью приложения проходит только в контексте роли `CEO` или служебном `SYSTEM` (`core.rls.SYSTEM_ROLE`). Фоновая задача, загружающая курсы, обязана открывать `rls_context(company_id, role=SYSTEM_ROLE)`. Создание пользователя и смена его роли, активности, e-mail — только в контексте CEO (триггер `identity_user_write_guard`). Помощник для других модулей: `core.rls.ceo_write_policy_sql(table, events)`.


## Дополнения (пакет 8, 12.12.2026)

- **Обход компаний фоновой задачей.** `apps.core.selectors.system_company_ids()` внутри `rls_context(None, role=rls.SYSTEM_ROLE)` возвращает идентификаторы активных компаний (функция БД `core_system_company_ids`, миграция core 0008). В контексте пользователя — пустой список. Дальше задача открывает `rls_context(company_id, role=SYSTEM_ROLE)` на каждую компанию. Для AGENT-03: `apps/recurring/tasks.py` сейчас берёт `Company.objects` — под ролью приложения без контекста этот список пуст; перейти на селектор.
- **Расписание celery-beat** собирается автоматически из `apps/<module>/schedule.py` (`BEAT_SCHEDULE`) в `settings.CELERY_BEAT_SCHEDULE`; повтор имени задачи — ошибка запуска. Общий файл настроек не правят.
- **`GET /healthz`** — проверка живости (только «БД отвечает»), вне `/api/v1`, без аутентификации и без данных.
- **Данные входа других пользователей** (пароль, флаг смены пароля, блокировка, устройство 2FA, резервные коды, сессии) под ролью приложения меняет только CEO или служебный контекст — триггер identity 0006. Свои данные пользователь меняет сам; до входа (контекст без пользователя) ограничения нет.
- **`manage.py db_fingerprint`** — отпечаток базы (счётчики строк таблиц приложения, обороты книги по счетам, число несбалансированных проводок) для сверки копии с источником: `--compare <файл>`.
