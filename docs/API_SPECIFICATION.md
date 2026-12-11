# API_SPECIFICATION — контракты API v1 (проект, STAGE 0)

Владелец документа: AGENT-04 (как потребитель API). Статус: **проект контракта на утверждение ORCHESTRATOR**.
Реализуют контракт владельцы backend-модулей согласно `CLAUDE.md` §3. Изменять утверждённый контракт
в одностороннем порядке запрещено: изменение = запрос ORCHESTRATOR + запись в `DECISION_LOG.md`.
Машиночитаемая версия (OpenAPI 3.1, drf-spectacular) генерируется из кода и сверяется с этим документом в CI.

Имена модулей, ролей, статусов и счетов — строго по канону `CLAUDE.md`.

---

## 1. Общие соглашения

### 1.1. Базовые принципы

| Параметр | Значение |
|---|---|
| Базовый путь | `/api/v1` |
| Формат | JSON, UTF-8, `Content-Type: application/json`; загрузка файлов — `multipart/form-data` |
| Именование | `snake_case` для полей, множественное число для коллекций, `kebab-case` в сегментах пути |
| Идентификаторы | UUID v7 (строка); человекочитаемые номера (`number`) — отдельное поле |
| Деньги | **строка-десятичная** с точкой и ровно 2 знаками: `"30000.00"`. Числа JSON для денег запрещены |
| Курсы | строка, до 8 знаков: `"10.92500000"` |
| Количество | строка, до 4 знаков: `"100.0000"` |
| Валюта | ISO 4217: `"TJS"`, `"USD"` |
| Время | ISO 8601 в UTC: `"2027-01-15T06:30:00Z"`; UI показывает в `Asia/Dushanbe` |
| Даты (операционный день, срок оплаты) | `"2027-01-15"` — календарная дата в `Asia/Dushanbe` |
| Язык сообщений | заголовок `Accept-Language: ru | en | tg`; коды ошибок не локализуются |
| Компания | определяется сессией пользователя; `company_id` в запросах клиент **не передаёт** и подменить не может |

### 1.2. Денежный объект

Везде, где сумма может быть в иностранной валюте:

```json
{
  "amount": "1000.00",
  "currency": "USD",
  "fx_rate": "10.92500000",
  "fx_rate_date": "2027-01-15",
  "fx_rate_source": "NBT",
  "amount_base": "10925.00"
}
```

`fx_rate_source`: `NBT` (Национальный банк Таджикистана), `MANUAL`, `ACTUAL` (фактический курс обмена).
`amount_base` всегда в TJS и рассчитывается сервером; клиент его не присылает.

### 1.3. Аутентификация и сессия

- Сессионная cookie `sessionid` (`HttpOnly`, `Secure`, `SameSite=Lax`), серверное хранение сессий.
- CSRF: cookie `csrftoken` + заголовок `X-CSRFToken` для всех небезопасных методов.
- 2FA (TOTP) обязательна для всех ролей. Сессия без пройденного второго фактора имеет доступ только к `/auth/*`.
- Повышение подтверждения (step-up): для особо чувствительных команд (отмечены **⚑**) требуется свежий TOTP-код
  (не старше 5 минут) — заголовок `X-OTP-Code` либо предварительный `POST /auth/step-up`.
- Bearer-токены, API-ключи пользователей и «вечные» токены в v1 отсутствуют.

### 1.4. Идемпотентность

- Заголовок `Idempotency-Key: <UUID>` **обязателен для всех финансовых POST** (отмечены **$**). Без него — `400 idempotency_key_required`.
- Повтор с тем же ключом и тем же телом → исходный ответ (тот же статус и тело), заголовок `Idempotent-Replay: true`.
- Тот же ключ с другим телом → `409 idempotency_key_conflict`.
- Ключ хранится не менее 30 дней и связан с `journal_entry.idempotency_key`.
- Клиент генерирует ключ при открытии формы, а не при нажатии кнопки (защита от двойного клика и повторной отправки при обрыве сети).

### 1.5. Оптимистичная блокировка

Изменяемые сущности (черновики, карточки) возвращают `version` (целое). `PATCH` и командные эндпоинты принимают
`If-Match: "<version>"`; при несовпадении — `412 version_mismatch`. Финансовая конкурентность дополнительно
решается на сервере (`SELECT … FOR UPDATE`).

### 1.6. Пагинация, фильтрация, сортировка

- Курсорная: `?limit=50&cursor=<opaque>`; `limit` 1…200, по умолчанию 50.

```json
{ "results": [ … ], "next_cursor": "eyJpZCI6…", "prev_cursor": null, "has_more": true }
```

- Общее количество не возвращается по умолчанию; `?include_total=true` доступно только там, где это указано.
- Фильтры — query-параметры: `?status=…&date_from=2027-01-01&date_to=2027-01-31&project_id=…&currency=TJS`.
- Сортировка: `?ordering=-created_at` (разрешённые поля перечислены у ресурса).
- Поиск: `?q=…` — ищет **только в объектах, доступных пользователю**.

### 1.7. Формат ошибок

```json
{
  "error": {
    "code": "insufficient_free_funds",
    "message": "Недостаточно свободных средств на счёте.",
    "details": [ { "field": "amount", "code": "exceeds_available", "message": "…" } ],
    "request_id": "01JH…"
  }
}
```

| HTTP | Когда |
|---|---|
| 400 | неверный формат, отсутствует `Idempotency-Key` |
| 401 | нет сессии / не пройден 2FA (`code: two_factor_required`) |
| 403 | роль не допускает действие (`permission_denied`), требуется step-up (`step_up_required`) |
| 404 | объект не существует **или недоступен пользователю** (существование скрытых объектов не раскрывается) |
| 409 | конфликт состояния (`invalid_state_transition`, `already_posted`, `period_closed`, `idempotency_key_conflict`, `duplicate_suspected`) |
| 412 | `version_mismatch` |
| 413 / 415 | файл слишком большой / недопустимый тип |
| 422 | нарушение бизнес-правила (`insufficient_free_funds`, `exceeds_approved_amount`, `budget_exceeded`, `missing_required_documents`, `unbalanced_entry`) |
| 429 | rate limit (`Retry-After`) |
| 503 | недоступен внешний сервис (AI, курсы НБТ) — `code: external_service_unavailable`; финансовые операции при этом работают |

Правило: обращение к конфиденциальному ресурсу без прав (домашняя касса, модуль `director`, чужая компания) всегда даёт
`404`, а попытка фиксируется в `audit` как событие безопасности.

### 1.8. Предупреждения (не ошибки)

Бизнес-операции, которые разрешены, но требуют внимания, возвращают `2xx` и массив `warnings`:

```json
{ "data": { … }, "warnings": [ { "code": "budget_threshold_reached", "message": "…", "context": { "used_percent": "86.40" } } ] }
```

Коды: `budget_threshold_reached`, `free_funds_insufficient_future_funding`, `price_deviation`, `duplicate_suspected`,
`limit_violation_recorded`, `ai_check_unavailable_manual_review_required`.

### 1.9. Командные эндпоинты

Статусы **никогда** не меняются через `PATCH`. Переход состояния = `POST /<resource>/{id}/<action>`.
Каждая команда: проверяет роль и объектные права, проверяет допустимость перехода, пишет `audit`, возвращает обновлённый объект.

### 1.10. Неизменяемость

- Для проведённых операций (`journal_entry`, оплаты, поступления, подтверждённые передачи, обмены, выплаты, утверждённые
  ведомости) методы `PUT`, `PATCH`, `DELETE` **отсутствуют** (ответ `405`) — для всех ролей, включая `CEO`.
- Исправление — только `POST /adjustments` → утверждение `CEO` → сторно/корректирующая проводка.
- `DELETE` существует только для черновиков (`DRAFT`) собственных объектов и для неотправленных вложений.
- Справочники не удаляются, а деактивируются: `POST …/{id}/deactivate`.

### 1.11. Фильтрация ответа по роли

Сериализаторы зависят от роли: недоступные поля **отсутствуют в ответе** (не `null`, не `0`).
Примеры: `CASHIER` не получает агрегаты по компании и чужие счета; `ACCOUNTANT` не получает `balance`
офисной кассы и банков; `REQUESTER` не получает бюджет проекта и резервы. Одинаковые правила действуют в
списках, карточках, поиске, экспортах, уведомлениях и AI-инструментах. Источник правил — `docs/RBAC_MATRIX.md` (AGENT-01).

### 1.12. Обозначения в таблицах

- Роли: `CEO`, `CSH` (`CASHIER`), `ACC` (`ACCOUNTANT`), `ENG` (`CHIEF_ENGINEER`), `REQ` (`REQUESTER`).
- `own` — только собственные/назначенные объекты; `*` — все объекты компании.
- **$** — финансовый POST, обязателен `Idempotency-Key`. **⚑** — требуется step-up 2FA.

### 1.13. Версионирование и совместимость

- Мажорная версия в пути (`/api/v1`). Внутри v1 допускаются только обратно-совместимые изменения (новые необязательные поля, новые эндпоинты).
- Клиент обязан игнорировать неизвестные поля. Новые значения enum — только с согласованием ORCHESTRATOR.
- Устаревание: заголовки `Deprecation` и `Sunset`, запись в `CHANGELOG.md`.
- `GET /api/v1/meta` → `{ "api_version", "build", "server_time", "timezone": "Asia/Dushanbe", "base_currency": "TJS" }`.

### 1.14. Rate limiting

Вход: 5 попыток / 15 мин на учётную запись и IP. Чтение: 600 запросов/мин на сессию. Финансовые POST: 60/мин.
Экспорт: 10/мин. AI-чат: 20 сообщений/мин (плюс бюджет расходов в `ai`). Заголовки `X-RateLimit-*`.

---

## 2. `identity` — аутентификация, пользователи, роли (AGENT-01)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| POST | `/auth/login` | логин + пароль → сессия в состоянии «ожидает 2FA» | все (аноним) |
| POST | `/auth/2fa/verify` | проверка TOTP / резервного кода | все |
| POST | `/auth/2fa/setup` , `/auth/2fa/confirm` | первичная привязка TOTP | все (свои) |
| POST | `/auth/step-up` | свежий TOTP для чувствительных команд | все |
| POST | `/auth/logout` | завершение сессии | все |
| POST | `/auth/password/change` | смена пароля | все (свои) |
| GET | `/auth/me` | профиль, роль, **список разрешений** (`permissions[]`), язык, тема | все |
| PATCH | `/auth/me/preferences` | `language` (`ru`/`en`/`tg`), `theme` (`light`/`dark`/`system`) | все |
| GET | `/auth/sessions` ; POST `/auth/sessions/{id}/revoke` | свои активные сессии | все (свои) |
| GET, POST | `/users` | список / создание пользователя | CEO ⚑ |
| GET, PATCH | `/users/{id}` | карточка / изменение (ФИО, контакты) | CEO |
| POST | `/users/{id}/set-role` | смена роли | CEO ⚑ |
| POST | `/users/{id}/grant` , `/revoke` | точечные разрешения (например, `requests.create` для `ENG`) | CEO ⚑ |
| POST | `/users/{id}/deactivate` , `/activate` , `/reset-2fa` , `/force-logout` | управление доступом | CEO ⚑ |
| GET | `/auth/login-history` | журнал входов (свои; все — CEO) | все own / CEO * |

`GET /auth/me` (фрагмент):

```json
{
  "id": "…", "full_name": "…", "role": "ACCOUNTANT",
  "permissions": ["requests.create", "requests.pay_assigned", "documents.verify", "fx.exchange"],
  "language": "ru", "theme": "system",
  "two_factor_enabled": true, "company": { "id": "…", "name": "ООО «ИТ-ХОНА»" }
}
```

UI строит навигацию по `permissions`, но это только удобство: проверка всегда выполняется на сервере.
Восстановление доступа директора — офлайн-процедура (см. `BACKUP_RESTORE_GUIDE.md`), эндпоинта «скрытого администратора» нет.

---

## 3. `core` — компания, настройки, валюты, курсы (AGENT-01)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/company` | реквизиты компании (без банковских — для не-CEO) | все |
| GET, PATCH | `/settings` | настройки: время закрытия дня, порог бюджета (%), сроки отчёта по подотчёту, лимиты обмена, время AI-отчёта | GET: CEO; PATCH: CEO ⚑ |
| GET | `/settings/public` | настройки, нужные UI всех ролей (формат, язык, время закрытия дня) | все |
| GET | `/currencies` | справочник валют, признак `is_active` | все |
| POST | `/currencies/{code}/activate` , `/deactivate` | управление активными валютами | CEO |
| GET | `/fx-rates?currency=USD&date=…` | курсы на дату (история не изменяется) | все |
| POST | `/fx-rates` | ручной ввод курса на дату (`source: MANUAL`); на уже использованную дату — только новая запись, старая не меняется | CEO, ACC |
| POST | `/fx-rates/sync` | запросить загрузку курса НБТ (фоновая задача) | CEO |

---

## 4. `audit` — журнал аудита (AGENT-01)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/audit/events` | журнал: `actor`, `action`, `object_type`, `object_id`, `at`, `ip`, `diff`, `hash` | CEO |
| GET | `/audit/objects/{type}/{id}` | история конкретного объекта (в карточках — вкладка «История») | CEO *; остальные — только по своим объектам и без скрытых полей |
| POST | `/audit/verify-integrity` | проверка хеш-цепочки (фоновая задача) | CEO |
| GET | `/audit/security-events` | попытки несанкционированного доступа | CEO |

Методов записи/изменения/удаления нет.

---

## 5. `documents` — файлы и документы (AGENT-01 хранилище / AGENT-02 матрица и распределение)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| POST | `/documents` | загрузка (`multipart`): `file`, `doc_type`, `payment_request_id?`, метаданные | CEO, ACC, CSH, REQ, ENG (к своим объектам) |
| GET | `/documents?payment_request_id=…` | список | по правам на родительский объект |
| GET | `/documents/{id}` | карточка: тип, реквизиты, статус антивируса, статус проверки, распределение | по правам на объект |
| GET | `/documents/{id}/download-url` | краткоживущая (≤ 60 с) подписанная ссылка; факт выдачи журналируется | по правам на объект |
| PATCH | `/documents/{id}` | реквизиты (номер, дата, поставщик, сумма) — пока документ не проверен | загрузивший, ACC, CEO |
| DELETE | `/documents/{id}` | только пока родитель в `DRAFT` и документ не распределён | загрузивший |
| POST | `/documents/{id}/allocations` **$** | распределить сумму документа на заявку/оплату: `payment_request_id`, `payment_id?`, `amount` | ACC, CEO |
| POST | `/documents/{id}/allocations/{aid}/revoke` | отзыв распределения до проверки | ACC, CEO |
| POST | `/documents/{id}/verify` | ручная проверка: `result: OK | DISCREPANCY`, `comment` | ACC (назначенные), CEO |
| POST | `/documents/{id}/void` | пометить недействительным (файл не удаляется) | CEO |
| GET | `/documents/{id}/ai-checks` | результаты проверок AI-01 | ACC (свои), CEO |
| GET | `/document-requirements` | матрица обязательных документов по категориям | CEO, ACC |
| PUT | `/document-requirements/{category_id}` | изменение матрицы | CEO ⚑ |

`doc_type`: `WAYBILL` (накладная), `CASH_RECEIPT` (кассовый чек), `SALES_RECEIPT` (товарный чек), `CONTRACT`, `INVOICE` (счёт),
`PAYMENT_ORDER`, `ACCEPTANCE_ACT`, `RECEIPT_SLIP` (квитанция), `ACKNOWLEDGEMENT` (расписка), `TIMESHEET`, `OTHER`.

Правила контракта: сумма распределений документа ≤ суммы документа (`422 allocation_exceeds_document`);
при совпадении хеша файла или реквизитов — `warnings: duplicate_suspected` со ссылкой на найденный документ
(ссылка выдаётся только если пользователь имеет к нему доступ). Файл проходит проверку типа и ClamAV; до результата
`antivirus_status: PENDING`, скачивание недоступно.

---

## 6. `ledger` — проводки и периоды (AGENT-02)

Прямого создания проводок через API **нет**: проводки создают только доменные команды через `ledger.services.post_entry`.

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/ledger/accounts` | план счетов (канон §5) | CEO |
| GET | `/ledger/entries` | журнал проводок; фильтры: `account`, `date_from/to`, `project_id`, `counterparty_id`, `employee_id`, `payment_request_id`, `source_type` | CEO |
| GET | `/ledger/entries/{id}` | проводка со строками, ссылка на исходный объект и на сторно | CEO |
| GET | `/ledger/accounts/{code}/turnover` | обороты и сальдо по счёту с аналитиками | CEO |
| GET | `/ledger/trial-balance?date=…` | оборотно-сальдовая ведомость, контроль сбалансированности | CEO |
| GET | `/periods?type=DAY|MONTH|YEAR` | периоды и статусы (`OPEN`, `CLOSED`, `REOPENED`) | CEO; CSH/ACC — только статус текущего дня/месяца |
| GET | `/periods/{id}/close-check` | проверки перед закрытием: кассы, банки, подотчёт, незакрытые заявки, неподтверждённые операции, расхождения, корректировки | CEO |
| POST | `/periods/{id}/close` **$ ⚑** | закрыть период (блокирующие проверки → `422` с перечнем; незакрытые обязательства переносятся и показываются) | CEO |
| POST | `/periods/{id}/reopen` **⚑** | повторно открыть; `reason` обязателен | CEO |

Строка проводки в ответе:

```json
{ "account": "1020", "side": "DEBIT", "amount": "1000.00", "currency": "USD", "fx_rate": "10.92500000",
  "amount_base": "10925.00", "money_account_id": "…", "project_id": null, "payment_request_id": null }
```

Операция в закрытом периоде → `409 period_closed`.

---

## 7. `treasury` — счета, передачи, сверка, обмен, резервы (AGENT-02)

### 7.1. Денежные счета

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/money-accounts` | список счетов, **видимых пользователю** | CEO *; CSH — своя офисная касса; ACC — только назначенные банковские счета **без баланса** |
| GET | `/money-accounts/{id}` | карточка | то же |
| POST | `/money-accounts` ; PATCH `/{id}` | создание / изменение (название, ответственный) | CEO ⚑ |
| POST | `/money-accounts/{id}/deactivate` | деактивация при нулевом остатке | CEO |
| GET | `/money-accounts/{id}/operations` | история операций счёта | CEO *; CSH — своя касса |
| POST | `/money-accounts/{id}/opening-balance` **$ ⚑** | ввод начального остатка (Дт счёт Кт 3090) | CEO |
| GET | `/treasury/summary` | общий остаток, свободно, резервы, в пути, по валютам | **только CEO** |

`money_account`: `id`, `name`, `type` (`HOME_CASH`, `OFFICE_CASH`, `BANK`), `currency`, `responsible_user_id`,
`opening_balance`, `balance`, `reserved`, `available` (= `balance − reserved`), `last_reconciled_at`, `is_active`.
Счета типа `HOME_CASH` возвращаются только `CEO`; для остальных ролей они не существуют (`404`, отсутствуют в списках,
фильтрах, автодополнении и в полях `from/to` чужих передач — вместо этого контрагентом передачи показывается «Генеральный директор»).
Для `ACC` поля `balance`, `reserved`, `available`, `opening_balance` отсутствуют.

### 7.2. Передачи денег

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/transfers` | список (свои: как отправитель или получатель) | CEO *; CSH own; ACC own |
| GET | `/transfers/{id}` | карточка | участники, CEO |
| POST | `/transfers` | создать (`CREATED`): `from`, `to`, `amount`, `currency`, `purpose`, `payment_request_id?`, `comment` | CEO, CSH, ACC (в рамках полномочий) |
| POST | `/transfers/{id}/send` **$** | отправитель подтверждает выдачу → `AWAITING_CONFIRMATION`; Дт 1040 Кт счёт-источник | отправитель |
| POST | `/transfers/{id}/confirm-receipt` **$** | получатель подтверждает сумму `received_amount` → `RECEIVED`; Дт получатель Кт 1040 | получатель |
| POST | `/transfers/{id}/report-discrepancy` **$** | получатель указывает иную сумму → `DISCREPANCY`, уведомление CEO; автоматического исправления нет | получатель |
| POST | `/transfers/{id}/resolve-discrepancy` **$ ⚑** | решение директора (через корректировку) | CEO |
| POST | `/transfers/{id}/cancel` | отмена до отправки (`CREATED` → `CANCELLED`) | создатель, CEO |

Стороны передачи (`from`, `to`) — объект `{ "kind": "MONEY_ACCOUNT" | "EMPLOYEE_ACCOUNTABLE", "id": "…" }`.
Допустимые направления (контракт): `HOME_CASH ↔ OFFICE_CASH`, `HOME_CASH/OFFICE_CASH ↔ BANK`, `OFFICE_CASH → EMPLOYEE_ACCOUNTABLE`
(выдача под отчёт, см. §9), `EMPLOYEE_ACCOUNTABLE → OFFICE_CASH` (возврат). Со стороны `HOME_CASH` обе команды выполняет `CEO`.
Статус `SENT` канона используется как мгновенное промежуточное состояние внутри команды `send`; клиенту возвращается `AWAITING_CONFIRMATION`
(см. «Расхождения с каноном» в отчёте агента).

### 7.3. Ежедневная сверка кассы

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/cash-reconciliations?money_account_id=…` | история сверок | CEO *; CSH — своя касса |
| GET | `/cash-reconciliations/preview?money_account_id=…&date=…` | расчётные данные дня: остаток на начало, получено, выдано, оплаты, возвраты, обмен, расчётный остаток | CEO; CSH — своя касса |
| POST | `/cash-reconciliations` **$** | фиксация: `money_account_id`, `date`, `actual_balance` (по каждой валюте), `explanation?` | CSH (офисная), CEO (домашняя и любая) |
| POST | `/cash-reconciliations/{id}/explain` | объяснение расхождения | CSH |
| POST | `/cash-reconciliations/{id}/request-adjustment` | создать запрос на корректировку из расхождения | CSH, CEO |

При `actual ≠ calculated`: статус `DISCREPANCY`, уведомление CEO, остаток **не** исправляется.

### 7.4. Обмен валют

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/fx-exchanges` | список | CEO *; CSH/ACC own |
| POST | `/fx-exchanges/quote` | расчёт без проведения: эквивалент, отклонение от курса НБТ, проверка лимита | CEO, CSH, ACC |
| POST | `/fx-exchanges` **$** | провести обмен: `from` (сторона), `from_amount`, `from_currency`, `to`, `to_amount`, `to_currency`, `actual_rate`, `fee_amount`, `fee_currency`, `executed_at`, `comment` | CEO, CSH, ACC — в пределах лимитов |
| GET | `/fx-revaluations` ; POST `/fx-revaluations` **$** | переоценка валютных остатков на дату (4031/6051) | CEO |

Превышение лимита → `422 fx_limit_exceeded` (нужна предварительно утверждённая директором заявка/разрешение).

### 7.5. Резервы

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/reservations?status=ACTIVE` | резервы по заявкам: сумма, валюта, счёт/фонд, остаток резерва, `funding_mode` (`FUNDED` / `FUTURE_FUNDING`) | CEO |
| GET | `/reservations/summary` | остаток / резерв / свободно по валютам и счетам | CEO |

Резервы создаются и освобождаются только командами заявок (утверждение, оплата, отмена). Ручного API нет.
`funding_mode: "FUTURE_FUNDING"` — обязательство с будущим финансированием (не обеспечено наличными).

---

## 8. `requests` — финансовые заявки (AGENT-02)

### 8.1. Ресурс

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/payment-requests` | список; фильтры по трём осям, `is_closed`, проекту, инициатору, сроку, приоритету | CEO *; ACC — свои и назначенные; CSH — утверждённые к оплате из его кассы; REQ, ENG — свои |
| POST | `/payment-requests` | создать черновик | CEO, ACC, REQ, ENG (при разрешении `requests.create`) |
| GET | `/payment-requests/{id}` | карточка с агрегатами | по правам на объект |
| PATCH | `/payment-requests/{id}` | правка — только в `DRAFT` / `RETURNED`, только инициатор | инициатор |
| DELETE | `/payment-requests/{id}` | только `DRAFT`, ни разу не отправленный | инициатор |
| GET | `/payment-requests/{id}/timeline` | история согласования, оплат, документов, AI-проверок | по правам на объект |
| GET | `/payment-requests/{id}/print` | печатная форма (PDF) | по правам на объект |
| GET, POST, PATCH, DELETE | `/payment-requests/{id}/items[/{item_id}]` | позиции (изменение — только в черновике) | инициатор |

Поля: `number`, `date`, `initiator_id`, `responsible_id`, `project_id?`, `expense_category_id`, `budget_item?`, `purpose`,
`supplier_id?`, `currency`, `requested_amount`, `approved_amount`, `due_date`, `priority` (`LOW`, `NORMAL`, `HIGH`, `URGENT`),
`approval_status`, `payment_status`, `document_status`, `is_closed`, `closed_at`, `closed_by`, `recurring_schedule_id?`, `version`.

Позиция: `product_id?`, `name`, `manufacturer`, `model`, `quantity`, `unit`, `unit_price`, `total`.

Блок `totals` (рассчитывается сервером; UI ничего не пересчитывает):

```json
"totals": {
  "approved": "30000.00", "issued_accountable": "22000.00", "paid": "22000.00",
  "documented": "18000.00", "undocumented": "4000.00",
  "remaining_to_pay": "8000.00", "to_return": "0.00", "returned": "0.00",
  "reserved": "8000.00", "over_limit": "0.00"
}
```

Для `REQ` и `ENG` из `totals` возвращаются только `approved`, `paid`, `remaining_to_pay`; поля `reserved`, сведения о кассах-источниках и бюджете отсутствуют.

### 8.2. Команды

| POST `/payment-requests/{id}/…` | Переход / действие | Роли |
|---|---|---|
| `submit` | `DRAFT`/`RETURNED` → `SUBMITTED`; уходит непосредственно директору | инициатор |
| `withdraw` | `SUBMITTED` → `DRAFT` (до решения) | инициатор |
| `approve` **$ ⚑** | → `APPROVED`; тело: `approved_amount`, `funding_source?` (счёт/валюта), `allow_unfunded?`, `allow_budget_overrun?`, `comment`. Автоматически создаёт резерв | **CEO** |
| `return` | → `RETURNED` с замечаниями | CEO |
| `reject` | → `REJECTED`, `reason` | CEO |
| `cancel` **$** | → `CANCELLED`; освобождает неиспользованный резерв; запрещено при невозвращённых суммах | CEO; инициатор — только до утверждения |
| `request-additional-approval` | запрос увеличения утверждённой суммы: `amount`, `reason` | ACC, инициатор |
| `approve-additional` **$ ⚑** | утверждение увеличения (до-резервирование) | CEO |
| `assign` | назначить ответственного бухгалтера / кассу оплаты | CEO |
| `payments` **$** | зарегистрировать оплату (см. 8.3) | CSH, ACC (назначенные), CEO |
| `supplier-refunds` **$** | возврат от поставщика: `amount`, `received_by` — деньги попадают подотчётному лицу и подлежат возврату кассиру; автоматическое использование на другую закупку запрещено | ACC, CSH, CEO |
| `submit-for-verification` | документы собраны → очередь проверки | ACC |
| `verify` | итог проверки документов: `VERIFIED` / `DISCREPANCY` | ACC (не по собственным оплатам — правило из RBAC), CEO |
| `resolve-discrepancy` | решение по расхождению | CEO |
| `close-check` (GET) | что мешает закрытию: недостающие документы, непогашенный подотчёт, расхождения, AI-проверка недоступна | ACC, CEO |
| `close` **$** | закрытие; блокируется при `missing_required_documents`, `unreturned_accountable_funds`, `unresolved_discrepancy` | ACC (документально подтверждённые), CEO |
| `reopen` **⚑** | повторное открытие закрытой заявки, `reason` | CEO |

Ответ `approve` при нехватке свободных средств без `allow_unfunded`: `422 insufficient_free_funds` с расчётом
(`balance`, `reserved`, `available`, `shortfall`). С `allow_unfunded: true` — успех + `warnings: free_funds_insufficient_future_funding`,
резерв получает `funding_mode: "FUTURE_FUNDING"`.
Превышение бюджета без `allow_budget_overrun` → `422 budget_exceeded`.

AI **не имеет** доступа к командам этого раздела.

### 8.3. Оплаты по заявке

`POST /payment-requests/{id}/payments` **$**:

```json
{
  "paid_at": "2027-01-15T09:10:00Z",
  "source": { "kind": "EMPLOYEE_ACCOUNTABLE", "id": "…" },
  "amount": "10000.00", "currency": "TJS",
  "payment_method": "CASH",
  "recipient_supplier_id": "…",
  "performed_outside_platform": false,
  "comment": ""
}
```

- `source.kind`: `MONEY_ACCOUNT` (кассир из офисной кассы, банк) или `EMPLOYEE_ACCOUNTABLE` (бухгалтер из подотчёта).
- Сумма сверх `approved_amount` без дополнительного утверждения → `422 exceeds_approved_amount`.
- Если оплата фактически уже произведена вне платформы с нарушением лимита: `performed_outside_platform: true` +
  `violation_reason` — операция регистрируется, `payment_status: OVERPAID`, `warnings: limit_violation_recorded`, немедленное уведомление CEO.
- Подозрение на повторную оплату (тот же поставщик/сумма/заявка в коротком интервале) → `409 duplicate_suspected`;
  повтор с `confirm_not_duplicate: true` и комментарием разрешён и журналируется.

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/payment-requests/{id}/payments` | история оплат | по правам на заявку |
| GET | `/payments/{id}` | карточка оплаты, связанные документы и проводка (ссылка на проводку — только CEO) | по правам |

`PATCH`/`DELETE` оплаты отсутствуют.

---

## 9. `accountable` — подотчётные средства (AGENT-02)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/accountable/balances` | остатки по сотрудникам и валютам | CEO *; ACC — только свой; CSH — выданное им и возвращённое ему |
| GET | `/accountable/employees/{id}` | карточка: получено, оплачено, подтверждено, не подтверждено, возвращено, остаток, сроки | CEO; сам сотрудник |
| GET | `/accountable/employees/{id}/operations` | движение | CEO; сам сотрудник |
| POST | `/accountable/issues` **$** | выдача под отчёт (создаёт передачу `OFFICE_CASH → EMPLOYEE_ACCOUNTABLE`): `employee_id`, `amount`, `currency`, `payment_request_ids[]`, `purpose`, `report_due_date` | CSH, CEO |
| POST | `/accountable/issues/{id}/confirm-receipt` **$** | сотрудник подтверждает получение (Дт 1100 Кт 1040) | получатель |
| POST | `/accountable/returns` **$** | возврат остатка кассиру (передача в обратную сторону) | ACC (сам), CEO |
| POST | `/accountable/returns/{id}/confirm-receipt` **$** | кассир подтверждает | CSH |
| GET | `/accountable/overdue` | просроченные отчёты | CEO; ACC — свои |

---

## 10. `adjustments` — корректировки (AGENT-02)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/adjustments` | список | CEO *; автор — свои |
| POST | `/adjustments` | запрос: `target_type`, `target_id`, `reason`, `original_data` (заполняет сервер), `corrected_data` | CEO, ACC, CSH (по своим операциям) |
| GET | `/adjustments/{id}` | карточка с «было / стало» и предпросмотром проводок | CEO; автор |
| POST | `/adjustments/{id}/approve` **$ ⚑** | утверждение → сторно/корректирующая проводка → `POSTED` | **CEO** |
| POST | `/adjustments/{id}/reject` | отклонение с причиной | CEO |

Статусы: `REQUESTED`, `APPROVED`, `REJECTED`, `POSTED`. Иных способов изменить проведённую операцию API не содержит.

---

## 11. `projects` — проекты, договоры, бюджеты (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/projects` | список | CEO — полные карточки; ACC, ENG, REQ — **сокращённый справочник** (`id`, `name`, `code`, `is_active`) для выбора в формах |
| POST | `/projects` ; PATCH `/{id}` | создание / изменение | **CEO** |
| GET | `/projects/{id}` | финансовая карточка | CEO |
| GET | `/projects/{id}/finance` | договор, план/факт поступлений, бюджет, расходы, резервы, задолженность, себестоимость, результат, рентабельность | CEO |
| POST | `/projects/{id}/archive` | закрытие проекта | CEO |
| GET, POST, PATCH | `/projects/{id}/contracts[/{cid}]` | договоры: стоимость, валюта, условия оплаты | CEO |
| GET, POST, PATCH | `/contracts/{cid}/stages[/{sid}]` | этапы: сумма, плановая дата, условие оплаты | CEO |
| POST | `/contracts/{cid}/stages/{sid}/accept` **$** | приёмка работ этапа (Дт 1200 Кт 4010; зачёт аванса 2020) | CEO |
| GET | `/projects/{id}/budget` | версии бюджета, строки по `budget_item`: план, факт, резерв, остаток, % | CEO |
| POST | `/projects/{id}/budget/versions` | новая версия (черновик) | CEO |
| POST | `/projects/{id}/budget/versions/{vid}/approve` **⚑** | утверждение бюджета | CEO |
| GET, POST | `/project-funding-allocations` **$** | межпроектное финансирование: `source_project_id?`, `target_project_id?` / `target: ADMIN`, `amount`, `basis`, `decision_note` — управленческая аналитика источника денег, **доходы/расходы проектов не меняет** | CEO |

`budget_item`: `EQUIPMENT`, `MATERIALS`, `INSTALLATION`, `SUBCONTRACTORS`, `TRANSPORT`, `MEALS`, `TRAVEL`, `EQUIPMENT_RENTAL`, `OTHER`.

---

## 12. `counterparties` — заказчики и поставщики (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/customers` ; GET `/customers/{id}` | заказчики | CEO |
| POST | `/customers` ; PATCH `/customers/{id}` | создание / изменение | CEO |
| GET | `/suppliers` | поставщики | CEO — полностью; ACC — карточки без общей задолженности (кроме назначенных к оплате); REQ, ENG, CSH — справочник (`id`, `name`) |
| POST | `/suppliers` | создание (с проверкой дубликатов по названию/ИНН) | CEO, ACC |
| PATCH | `/suppliers/{id}` | изменение | CEO, ACC |
| GET | `/suppliers/{id}/statement` | закупки, накладные, авансы, оплаты, задолженность, просрочка, проекты | CEO |
| POST | `/…/{id}/deactivate` | деактивация | CEO |

---

## 13. `receivables` — поступления от заказчиков, дебиторка (AGENT-03)

**Все эндпоинты раздела — только `CEO`.** Для остальных ролей ресурсы не существуют (`404`).

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/customer-receipts` ; `/customer-receipts/{id}` | список / карточка |
| POST | `/customer-receipts` **$** | регистрация: `customer_id`, `project_id`, `contract_id`, `stage_id?`, `kind` (`ADVANCE`, `STAGE_PAYMENT`, `PARTIAL`, `FINAL`), `amount`, `currency`, `fx_rate?`, `money_account_id` (в т. ч. `HOME_CASH`), `method` (`CASH`, `BANK`), `received_at` |
| POST | `/customer-refunds` **$ ⚑** | возврат заказчику |
| POST | `/customer-advances/{id}/offset` **$** | зачёт аванса в счёт принятых работ (Дт 2020 Кт 1200) |
| GET | `/receivables` | по заказчикам/договорам: стоимость договора, авансы получены, принято работ, зачтено, к оплате, **просрочено**, остаток договора |
| GET | `/receivables/aging` | просрочка по срокам (0–30, 31–60, 61–90, 90+) |
| GET, POST, PATCH | `/expected-receipts[/{id}]` | плановые поступления для платёжного календаря: `probability` (`CONFIRMED`, `FORECAST`) |

Просроченной считается только сумма с наступившим сроком по условиям договора, а не вся неоплаченная стоимость договора.

---

## 14. `payables` — закупки в долг, кредиторка (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/supplier-invoices` | накладные/счета поставщиков | CEO *; ACC — свои и назначенные |
| POST | `/supplier-invoices` **$** | закупка в долг: `supplier_id`, `project_id?`, `expense_category_id`, `budget_item?`, `items[]`, `amount`, `currency`, `due_date`, `document_id`, `payment_request_id?` → Дт 5010/6010/1500 Кт 2010 | ACC, CEO |
| GET | `/supplier-invoices/{id}` | карточка с погашениями | по правам |
| POST | `/supplier-invoices/{id}/payments` **$** | погашение (частичное) через утверждённую заявку: Дт 2010 Кт деньги — **расход повторно не признаётся** | ACC (назначенные), CSH, CEO |
| POST | `/supplier-advances` **$** | аванс поставщику по утверждённой заявке (Дт 1210) | ACC, CSH, CEO |
| POST | `/supplier-advances/{id}/offset` **$** | зачёт аванса по накладной | ACC, CEO |
| GET | `/payables` | задолженность по поставщикам, валютам, срокам | CEO |
| GET | `/payables/aging` | просрочка | CEO |

---

## 15. `loans` — денежные займы (AGENT-03)

**Только `CEO`** (назначенные платежи по займу бухгалтер видит как обычную назначенную заявку без карточки займа).

| Метод | Путь | Назначение |
|---|---|---|
| GET, POST | `/loans` | договор займа: `lender`, `principal`, `currency`, `interest_terms`, `issued_at`, `due_date` |
| GET | `/loans/{id}` | карточка: основной долг, начисленные/уплаченные проценты, график |
| POST | `/loans/{id}/drawdowns` **$** | получение денег (Дт деньги Кт 2040) — не доход |
| POST | `/loans/{id}/interest-accruals` **$** | начисление процентов (Дт 6030 Кт 2041) |
| POST | `/loans/{id}/repayments` **$** | погашение: `principal_amount`, `interest_amount` (основной долг — не расход) |
| GET | `/loans/{id}/schedule` | график погашения для платёжного календаря |

Займы собственника (счёт 2050) ведутся в модуле `director`.

---

## 16. `payroll` — зарплата (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/employees` | сотрудники | CEO, ACC — со ставками; ENG — производственные **без ставок и сумм** |
| POST, PATCH | `/employees[/{id}]` | карточка: `pay_type` (`FIXED_MONTHLY`, `DAILY_RATE`, `PIECEWORK`, `COMBINED`), подразделение | CEO; ACC — предложение изменений |
| GET | `/employees/{id}/rates` | история ставок | CEO, ACC |
| POST | `/employees/{id}/rates` **⚑** | новая ставка с даты (история не изменяется) | CEO |
| GET | `/timesheets` | табели | ENG — свои; ACC — переданные; CEO * |
| POST | `/timesheets` | черновик: `period`, строки (`employee_id`, `date`, `project_id`, `days`) | ENG |
| PATCH | `/timesheets/{id}` | правка в `DRAFT` / `RETURNED` | ENG |
| POST | `/timesheets/import` | импорт Excel → предпросмотр с ошибками сопоставления | ENG |
| POST | `/timesheets/{id}/submit` | передать бухгалтеру | ENG |
| POST | `/timesheets/{id}/return` | вернуть на исправление с замечаниями | ACC, CEO |
| POST | `/timesheets/{id}/accept` | принять к расчёту | ACC |
| GET | `/payroll-sheets` | ведомости | ACC, CEO |
| POST | `/payroll-sheets` | сформировать из принятых табелей/окладов: `period`, `scope` | ACC |
| PATCH | `/payroll-sheets/{id}/lines/{lid}` | премии, утверждённые удержания (в `DRAFT`) | ACC |
| POST | `/payroll-sheets/{id}/submit` | на утверждение | ACC |
| POST | `/payroll-sheets/{id}/approve` **$ ⚑** | утверждение = начисление (Дт 5020/6020 Кт 2030), резерв | **CEO** |
| POST | `/payroll-sheets/{id}/return` | вернуть на доработку | CEO |
| POST | `/payroll-sheets/{id}/payouts` **$** | выплата (частичная): `lines[] {employee_id, amount}`, `source` (Дт 2030 Кт деньги/подотчёт) | ACC, CSH, CEO |
| POST | `/salary-advances` **$** | аванс сотруднику по утверждённой заявке (Дт 1220) | ACC, CSH, CEO |
| GET | `/payroll-sheets/{id}/ai-checks` | результаты AI-05 | ACC, CEO |
| GET | `/payroll/debts` | задолженность по зарплате по сотрудникам | CEO, ACC |

Статусы ведомости: `DRAFT`, `SUBMITTED`, `APPROVED`, `PARTIALLY_PAID`, `PAID`. Зарплата директора в этих ответах для `ACC` отсутствует (ведётся в `director`).
Повторная выплата сверх начисленного по строке → `422 payout_exceeds_accrued`.

---

## 17. `recurring` — регулярные платежи (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/recurring-schedules` | графики | CEO *; ACC — где он ответственный |
| POST, PATCH | `/recurring-schedules[/{id}]` | черновик графика: `payee`, `expense_category_id`, `amount`, `currency`, `periodicity`, `pay_day`, `responsible_id`, `required_doc_types[]`, `approved_limit`, `valid_from`, `valid_to` | CEO |
| POST | `/recurring-schedules/{id}/approve` **⚑** | утверждение графика (единовременное) | CEO |
| POST | `/recurring-schedules/{id}/suspend` , `/resume` , `/terminate` | управление | CEO |
| GET | `/recurring-schedules/{id}/occurrences` | сформированные заявки | CEO; ответственный |

Заявки создаются фоновой задачей (идемпотентно: одна заявка на график и период). Заявка в пределах графика создаётся сразу
`APPROVED`; изменение суммы/условий → заявка `SUBMITTED` и требует нового утверждения. Банк-переводы система не выполняет.

---

## 18. `expenses` — категории, административный бюджет, активы (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/expense-categories` | дерево категорий (`kind`: `PROJECT`, `ADMIN`, `ASSET`, `PERSONAL`) | все (без `PERSONAL` для не-CEO) |
| POST, PATCH | `/expense-categories[/{id}]` | управление | CEO |
| GET | `/admin-budget?year=…` | административный бюджет: план/факт по категориям и месяцам | CEO |
| POST | `/admin-budget/versions` ; POST `/admin-budget/versions/{id}/approve` **⚑** | версии бюджета | CEO |
| GET, POST | `/fixed-assets` | долгосрочные активы (счёт 1500) | CEO; ACC — создание по утверждённой заявке |
| GET, PUT | `/admin-allocation-method` **⚑** | методика распределения административных расходов по проектам | CEO |

---

## 19. `director` — личные взаиморасчёты директора (AGENT-03)

**Все эндпоинты — только `CEO`, все POST — ⚑.** Для остальных ролей — `404`; данные не попадают в поиск, отчёты, уведомления и AI-инструменты других ролей.

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/director/summary` | вложения, возвраты, личные расходы, зарплата, займы собственника, сальдо расчётов (2060, 2050, 3010) |
| GET | `/director/operations` | список операций |
| POST | `/director/contributions` **$** | личное вложение (Дт деньги Кт 3010) |
| POST | `/director/contribution-returns` **$** | возврат вложений |
| POST | `/director/personal-expenses` **$** | личный расход за счёт компании (Дт 2060) — в себестоимость проектов не попадает |
| POST | `/director/owner-loans` **$** ; `/director/owner-loans/{id}/repayments` **$** | займы собственника (2050) |
| POST | `/director/salary-payouts` **$** | выплата зарплаты директора |

---

## 20. `catalog` — товары, история закупок, цены (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/products?q=…` | поиск по производителю/модели/артикулу/альтернативным написаниям | CEO, ACC, REQ, ENG |
| POST, PATCH | `/products[/{id}]` | карточка: `manufacturer`, `full_name`, `model` (точная), `sku`, `specs`, `unit`, `category`, `aliases[]` | CEO, ACC |
| POST | `/products/merge-proposals` ; POST `/…/{id}/approve` | объединение дублей — **только вручную**, утверждает CEO; автоматического слияния моделей нет | ACC предлагает / CEO утверждает |
| GET | `/products/{id}/purchases` | история закупок (поставщик, дата, количество, цена, валюта, курс, проект) | CEO; ACC — только свои закупки |
| GET | `/products/{id}/price-stats` | последняя, мин., макс., средневзвешенная цена; поставщики | CEO |
| POST | `/price-analysis/compare` | сравнение позиции/заявки с историей: отклонение в % и деньгах, признаки несопоставимости (налоги, доставка, курс, партия, условия оплаты) | CEO; ACC — по своим заявкам, без чужих поставщиков |

Ответ сравнения содержит `comparable: true|false` и `caveats[]`; формулировка «переплата» в API не используется — только `deviation`.

---

## 21. `reports` — отчёты, календарь, экспорт (AGENT-04 рендер; данные — сервисы владельцев)

Подробные спецификации — `docs/REPORTS_SPEC.md`.

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/dashboard/ceo` | показатели главной панели (каждый с `drilldown` — готовой ссылкой-фильтром на исходные операции) | CEO |
| GET | `/dashboard/cashier` , `/dashboard/accountant` , `/dashboard/engineer` , `/dashboard/requester` | панели ролей | соответствующая роль |
| GET | `/reports` | каталог отчётов, доступных роли | все |
| GET | `/reports/{report_code}?period=…&…` | данные отчёта (JSON) | по матрице `REPORTS_SPEC.md` |
| POST | `/reports/{report_code}/exports` | заказать экспорт: `format` (`PDF`, `XLSX`), параметры → `202` + `export_id`; журналируется | по матрице |
| GET | `/exports/{id}` | статус: `PENDING`, `READY`, `FAILED`, `EXPIRED` | автор |
| GET | `/exports/{id}/download-url` | одноразовая ссылка (≤ 60 с), файл хранится ≤ 24 ч | автор |
| GET | `/payment-calendar?horizon=7|15|30` или `date_from/date_to`, `currency` | платёжный календарь | CEO |
| GET | `/search?q=…` | глобальный поиск по доступным объектам | все (с фильтрацией прав) |

`report_code`: `cash-flow`, `pnl`, `balance-sheet`, `cash-accounts`, `bank-operations`, `projects`, `budgets`, `accountable`,
`customers`, `suppliers`, `payroll`, `admin-expenses`, `purchase-prices`, `fx-operations`, `adjustments`, `ai-audit`.

Параметр периода: `period=day|week|month|quarter|year|custom` + `date` либо `date_from`/`date_to`.
Экспорт формируется **теми же сервисами и с теми же правами**, что и экранная версия; обойти права через экспорт нельзя.

Показатель панели:

```json
{ "code": "free_funds", "value": "20000.00", "currency": "TJS", "as_of": "2027-01-15T05:00:00Z",
  "delta": { "value": "-5000.00", "period": "day" },
  "drilldown": "/api/v1/reservations/summary" }
```

---

## 22. `notifications` (AGENT-04)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/notifications?is_read=false` | список своих уведомлений | все |
| GET | `/notifications/unread-count` | счётчик | все |
| POST | `/notifications/{id}/read` ; POST `/notifications/read-all` | отметка | все |
| GET, PATCH | `/notifications/preferences` | каналы по типам событий | все (Telegram — только CEO) |
| POST | `/notifications/telegram/link` ; `/unlink` **⚑** | привязка Telegram директора (одноразовый код) | CEO |
| GET | `/notifications/stream` | SSE-поток новых уведомлений | все |

Уведомление: `id`, `type`, `severity` (`INFO`, `WARNING`, `CRITICAL`), `title`, `body`, `object_type`, `object_id`, `url`, `created_at`, `is_read`.
Текст уведомления формируется с учётом прав получателя; в Telegram суммы, остатки и документы не передаются.

---

## 23. `ai` — AI Gateway, аудит, чат, отчёты (AGENT-05)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/ai/status` | доступность провайдера, включён ли внешний AI, расход бюджета | CEO |
| GET, PATCH | `/ai/settings` **⚑** | провайдер, включение/отключение внешнего AI, лимит расходов, маскирование | CEO |
| GET | `/ai/findings` | находки AI-01…AI-06: `agent`, `severity`, `object`, `evidence[]`, `confidence`, `status` | CEO *; ACC — по своим заявкам/документам (только AI-01, AI-05) |
| POST | `/ai/findings/{id}/acknowledge` , `/dismiss` , `/escalate` | обработка находки человеком | CEO; ACC — свои |
| POST | `/ai/checks` | запросить проверку объекта (`object_type`, `object_id`) → `202` | CEO, ACC (свои) |
| GET | `/ai/checks/{id}` | статус: `PENDING`, `DONE`, `FAILED`, `MANUAL_REVIEW_REQUIRED` | автор, CEO |
| GET, POST | `/ai/chat/sessions` | сессии персонального чата | **CEO** |
| POST | `/ai/chat/sessions/{id}/messages` | вопрос → ответ (SSE-стрим); в ответе `sources[]` — ссылки на отчёты/операции платформы | **CEO** |
| GET | `/ai/daily-reports` ; `/ai/daily-reports/{date}` | ежедневные отчёты 10:00; также `weekly`, `monthly` | **CEO** |
| GET | `/ai/request-log` | журнал AI-запросов и расходов | CEO |

Контрактные гарантии: у AI нет эндпоинтов записи в финансовые модули; при недоступности AI проверки получают
`MANUAL_REVIEW_REQUIRED` (а не «пройдено»), ответ `503 external_service_unavailable` затрагивает только раздел `/ai`.
Каждый числовой показатель в ответе чата получен детерминированным инструментом и снабжён `source`.

---

## 24. `importer` — мастер импорта истории 2026 (AGENT-05)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/import/batches` | пакеты импорта | CEO *; ACC, CSH — свои |
| POST | `/import/batches` | создать пакет: `data_kind`, файл (Excel/CSV/PDF/изображение) | CEO; ACC, CSH — разрешённые виды данных |
| GET | `/import/batches/{id}` | состояние шага и сводка | автор, CEO |
| POST | `/import/batches/{id}/analyze` | анализ структуры → `202` | автор |
| GET, PUT | `/import/batches/{id}/mapping` | сопоставление колонок и справочников | автор |
| POST | `/import/batches/{id}/validate` | проверка строк | автор |
| GET | `/import/batches/{id}/rows?status=ERROR|DUPLICATE|OK` | строки с ошибками и подозрениями на дубликаты | автор, CEO |
| PATCH | `/import/batches/{id}/rows/{row_id}` | исправить / исключить строку, решение по дубликату | автор |
| GET | `/import/batches/{id}/preview` | предварительный итог: что будет создано, влияние на остатки | автор, CEO |
| POST | `/import/batches/{id}/confirm` **$ ⚑** | подтверждение и импорт (идемпотентно; повторный импорт того же файла → `409 duplicate_import`) | **CEO** |
| GET | `/import/batches/{id}/report` | итоговый отчёт | автор, CEO |
| POST | `/import/batches/{id}/discard` | отменить пакет до подтверждения | автор, CEO |

Шаги (`step`): `UPLOADED`, `ANALYZED`, `MAPPED`, `VALIDATED`, `DEDUPLICATED`, `PREVIEWED`, `CONFIRMED`, `IMPORTED`, `REPORTED`.
`data_kind` по ролям: `ACC` — расходы, заявки, накладные, чеки, договоры, ведомости, разрешённая задолженность;
`CSH` — выдачи, передачи бухгалтеру, возвраты, остатки офисной кассы; `CEO` — всё, включая поступления, домашнюю кассу, банк, личные расчёты, начальные остатки.
Исторические операции без документов импортируются с признаком `is_unverified_history: true`.

---

## 25. Сквозные гарантии контракта (проверяются тестами AGENT-05)

1. Ни один эндпоинт не принимает `company_id` от клиента; данные другой компании → `404`.
2. `HOME_CASH`, `director`, `receivables`, `/treasury/summary`, `/dashboard/ceo`, `/ai/chat` — только `CEO`.
3. Ни один ответ для `ACC`/`CSH`/`ENG`/`REQ` не содержит общих балансов, прибыли и поступлений от заказчиков — ни в полях, ни в агрегатах, ни в `warnings`, ни в текстах ошибок.
4. Для проведённых операций нет `PUT`/`PATCH`/`DELETE`.
5. Все эндпоинты с **$** отклоняют запрос без `Idempotency-Key` и безопасно переживают повтор.
6. Экспорт, поиск, уведомления и AI используют те же проверки прав, что и основной API.

## 26. Открытые вопросы к контракту

См. финальный отчёт AGENT-04 и `docs/UI_CONCEPT.md` §16. Ключевые: проверка документов бухгалтером по собственным оплатам;
видимость карточек поставщиков для бухгалтера; список команд, требующих step-up 2FA; статус `SENT` передачи.
