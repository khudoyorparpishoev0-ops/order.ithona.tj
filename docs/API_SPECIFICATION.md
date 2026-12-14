# API_SPECIFICATION — контракты API v1 (v0.5: §2, §7, §11, §12 сверены с кодом)

Владелец документа: AGENT-04 (как потребитель API). Статус: **проект контракта на утверждение ORCHESTRATOR**.
Реализуют контракт владельцы backend-модулей согласно `CLAUDE.md` §3. Изменять утверждённый контракт
в одностороннем порядке запрещено: изменение = запрос ORCHESTRATOR + запись в `DECISION_LOG.md`.
Машиночитаемая версия (OpenAPI 3.1, drf-spectacular) генерируется из кода и сверяется с этим документом в CI.

Имена модулей, ролей, статусов и счетов — строго по канону `CLAUDE.md` (включая §6a и §9 — канон v0.2).
Первичный источник прав — `docs/RBAC_MATRIX.md`: где матрица строже, контракт следует матрице. Разделы, изменённые в STAGE 0.1, помечены **v0.2**; сводка изменений — §27.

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

`fx_rate_source` (**v0.2**, канон §6a): `NBT` (Национальный банк Таджикистана), `MANUAL` (ручной ввод), `ACTUAL_DEAL` (фактический курс сделки обмена), `CARRYING` (балансовый курс при выбытии валюты).
`amount_base` всегда в TJS и рассчитывается сервером; клиент его не присылает.

### 1.3. Аутентификация и сессия

- Сессионная cookie `sessionid` (`HttpOnly`, `Secure`, `SameSite=Lax`), серверное хранение сессий.
- CSRF: cookie `csrftoken` + заголовок `X-CSRFToken` для всех небезопасных методов.
- 2FA (TOTP) обязательна для всех ролей. Сессия без пройденного второго фактора имеет доступ только к `/auth/*`.
- Повышение подтверждения (step-up): для особо чувствительных команд (отмечены **⚑**) требуется свежий TOTP-код
  (не старше 5 минут): предварительный `POST /auth/2fa/step-up`; без него команда отвечает `403 mfa_step_up_required`.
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
| 422 | нарушение бизнес-правила (`insufficient_free_funds`, `exceeds_approved_amount`, `budget_exceeded`, `missing_required_documents`, `unbalanced_entry`, `self_close_limit_exceeded`, `recognition_exceeds_document`, `opening_source_conflict`) |
| 429 | rate limit (`Retry-After`) |
| 503 | недоступен внешний сервис (AI, курсы НБТ) — `code: external_service_unavailable`; финансовые операции при этом работают |

Правило: обращение к конфиденциальному ресурсу без прав (счёт «Деньги у генерального директора» 1005, домашняя касса, модуль `director`, чужая компания) всегда даёт
`404`, а попытка фиксируется в `audit` как событие безопасности.

### 1.8. Предупреждения (не ошибки)

Бизнес-операции, которые разрешены, но требуют внимания, возвращают `2xx` и массив `warnings`:

```json
{ "data": { … }, "warnings": [ { "code": "budget_threshold_reached", "message": "…", "context": { "used_percent": "86.40" } } ] }
```

Коды: `budget_threshold_reached`, `free_funds_insufficient_future_funding`, `price_deviation`, `duplicate_suspected`,
`limit_violation_recorded`, `ai_check_unavailable_manual_review_required`, `paid_without_document` (**v0.2**: оплата учтена как аванс поставщику, расход не признан), `historical_unconfirmed`.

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

**v0.4 — раздел полностью сверен с кодом `backend/apps/identity/api` (`urls.py`, `views.py`, `serializers.py`, `permissions.py`, `mfa.py`, `users.py`) и проверен в браузере против настоящего backend (`frontend/scripts/e2e-real.sh`).** Пометок «уточнить» не осталось; расхождения с прежним контрактом перечислены в §2.4.

### 2.1. Вход, второй фактор, сессии

| Метод | Путь | Тело → ответ | Доступ |
|---|---|---|---|
| GET | `/auth/csrf` | выставляет cookie `csrftoken`; `{"detail":"ok"}`. Клиент вызывает перед первым изменяющим запросом и передаёт значение cookie в `X-CSRFToken` | аноним |
| POST | `/auth/login` | `email`, `password` → `{"user": {…}, "mfa_required": true, "mfa_enrolled": bool}`. Сессия после пароля **неполноценная**. Неверные данные, неизвестный адрес и заблокированная учётная запись отвечают одинаково: `401 invalid_credentials`. Перебор → `429 too_many_attempts` | аноним |
| POST | `/auth/logout` | `204` | пароль принят |
| GET | `/auth/me` | `{"user": {"id","email","full_name","role","language","must_change_password"}, "full_session": bool, "mfa_enrolled": bool, "mfa_fresh": bool}`. Без сессии — `403 not_authenticated` | пароль принят |
| POST | `/auth/change-password` | `current_password`, `new_password` → `204`; остальные сессии пользователя завершаются, признак `must_change_password` снимается. Неверный текущий пароль — `401 invalid_credentials`; совпадает с текущим — `422 validation_error`; не проходит требования (не короче 12 символов, не распространённый, не только цифры) — `400 validation_error`, `details` — список строк | пароль принят |
| POST | `/auth/2fa/setup` | → `{"secret","otpauth_uri"}` (QR строит клиент, секрет показывается один раз). Устройство уже привязано — `409 mfa_already_enrolled` | пароль принят |
| POST | `/auth/2fa/confirm` | `code` → `{"recovery_codes": [10 кодов вида xxxx-xxxx-xxxx-xxxx], "full_session": bool}`; коды показываются один раз | пароль принят |
| POST | `/auth/2fa/verify` | `code` (TOTP) **или** `recovery_code` (ровно одно из двух) → `{"full_session": bool, "recovery_codes_left": n}`. Устройство не привязано — `409 mfa_not_enrolled` | пароль принят |
| POST | `/auth/2fa/step-up` | `code` (только TOTP, резервный код не принимается) → `{"mfa_fresh": true, "valid_seconds": 300}` | полноценная сессия |
| POST | `/auth/2fa/recovery-codes/regenerate` | → `{"recovery_codes": [...]}`; прежние коды перестают действовать | полноценная сессия ⚑ |
| GET | `/auth/sessions` | `{"results": [{"id","ip","user_agent","created_at","last_seen_at","mfa_passed_at","current"}]}` — только свои активные | полноценная сессия |
| POST | `/auth/sessions/{id}/terminate` | `204`; чужая или завершённая сессия — `404` | полноценная сессия |
| GET | `/security/login-attempts` | `{"results": [{"id","user","email","stage","success","reason","ip","user_agent","created_at"}]}` — последние 200 записей компании | CEO |

Правила второго фактора (по коду):

- **Полноценная сессия** = пароль + второй фактор + **нет** признака `must_change_password`. Пока пароль временный, `full_session` остаётся `false` даже после кода: сначала `POST /auth/change-password`.
- Порядок первого входа: пароль → смена временного пароля → привязка (`setup` → `confirm`) → приложение. Обычный вход: пароль → `verify`.
- Неверный код (TOTP или резервный) — `401 invalid_mfa_code`. После 5 неверных кодов за 15 минут — `429 mfa_locked` (в том числе для верного кода и для смены пароля).
- Каждый шаг TOTP принимается один раз (окно ±1 шаг по 30 секунд): повтор того же кода — `invalid_mfa_code`.
- Команды **⚑** требуют свежий код (не старше `MFA_FRESH_SECONDS`, по умолчанию 300 с; вход и привязка тоже считаются свежим кодом). Иначе — `403 mfa_step_up_required`; клиент вызывает `POST /auth/2fa/step-up` и повторяет исходный запрос. В период охлаждения после аварийного восстановления доступа — `403 recovery_cooldown`.
- Отказ CSRF: `POST /auth/login` — страница `403` Django без JSON; остальные команды — `403 permission_denied` с текстом «CSRF Failed: …».
- Запрос без полноценной сессии к `/auth/sessions`, `/users` и др. — `403 permission_denied`.

### 2.2. Пользователи (только CEO)

| Метод | Путь | Тело → ответ | Доступ |
|---|---|---|---|
| GET | `/users` | `{"results": [User]}` — пользователи своей компании | CEO |
| POST | `/users` | `email`, `password` (временный), `role`, `full_name?`, `language?` → `201 User`; пользователь создаётся с `must_change_password=true`. `409 email_taken`; `422 ceo_role_not_assignable` | CEO ⚑ |
| GET | `/users/{id}` | `User`; чужой или несуществующий — `404 not_found` | CEO |
| POST | `/users/{id}/block` , `/unblock` | → `User` | CEO ⚑ |
| POST | `/users/{id}/change-role` | `role` → `User`; `422 ceo_role_not_assignable` | CEO ⚑ |
| POST | `/users/{id}/reset-2fa` | устройство и резервные коды удаляются, пользователь привяжет заново → `User` | CEO ⚑ |
| POST | `/users/{id}/set-password` | `password` (временный) → `User` | CEO ⚑ |
| POST | `/users/{id}/terminate-sessions` | → `User` | CEO ⚑ |

`User` = `{"id","email","full_name","role","language","is_active","must_change_password","mfa_enrolled","last_login","created_at"}`.
Учётная запись директора через эти команды не изменяется: `409 ceo_account_protected` (в том числе для самого себя). Роль `CEO` не назначается.

### 2.3. Чего в коде нет (и клиент этим не пользуется)

- `PATCH /auth/me/preferences` — язык и тема хранятся в cookie браузера; сохранения в профиле нет.
- `PATCH /users/{id}` (изменение ФИО), точечные разрешения `grant`/`revoke`, поле `permissions` в `/auth/me`, поля `company`, `theme`.
- Заголовок `X-OTP-Code` не поддерживается — только предварительный `POST /auth/2fa/step-up`.
- Заголовок `Idempotency-Key` командами `identity` не требуется и не проверяется.

### 2.4. Расхождения кода с контрактом v0.3

| № | Было в контракте | В коде | Что сделано / кому |
|---|---|---|---|
| 1 | `/auth/step-up`, отказ `403 fresh_mfa_required` | `/auth/2fa/step-up`, `403 mfa_step_up_required` | клиент приведён к коду |
| 2 | `/auth/password/change` | `/auth/change-password`; неверный текущий пароль — `401`, а не ошибка поля | клиент приведён к коду |
| 3 | `/auth/sessions/{id}/revoke`, поля `device`, `is_current`; завершение ⚑ | `/terminate`, поля `user_agent`, `current`; свежий код **не** требуется | клиент приведён к коду |
| 4 | `/users/{id}/set-role`, `/deactivate`, `/activate`, `/force-logout` | `/change-role`, `/block`, `/unblock`, `/terminate-sessions` | клиент приведён к коду |
| 5 | `/auth/login-history` (свои; все — CEO) | `/security/login-attempts` (только CEO) | клиент не использует |
| 6 | без сессии `401` | `403 not_authenticated` (сессионная аутентификация DRF) | клиент обрабатывает оба |
| 7 | закрытый для роли ресурс — `404` (канон) | `/users`, `/users/{id}`, `/security/login-attempts` для не-CEO отвечают `403 permission_denied` | **вопрос AGENT-01**: привести к канону (404). Утечки данных нет: тело ответа без сведений; страница `/settings/users` для не-CEO отвечает 404 |
| 8 | сообщения об ошибках — на языке пользователя | текст `message` всегда русский | клиент показывает свой перевод по коду ошибки там, где код известен; для остальных — текст сервера. **Вопрос AGENT-01** |


---

## 3. `core` — компания, настройки, валюты, курсы (AGENT-01)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/company` | реквизиты компании (без банковских — для не-CEO) | все |
| GET, PATCH | `/settings` | настройки: время закрытия дня, порог бюджета (%), сроки отчёта по подотчёту, лимиты обмена, время AI-отчёта, **`accountant_self_close_limit`** (v0.2) | GET: CEO; PATCH: CEO ⚑ |
| GET | `/settings/history?key=accountant_self_close_limit` | **v0.2**: история изменений настройки (кто, когда, было / стало) | CEO |
| GET | `/settings/public` | настройки, нужные UI всех ролей (формат, язык, время закрытия дня) | все |
| GET | `/currencies` | справочник валют, признак `is_active` | все |
| POST | `/currencies/{code}/activate` , `/deactivate` | управление активными валютами | CEO |
| GET | `/fx-rates?currency=USD&date=…` | курсы на дату (история не изменяется) | все |
| POST | `/fx-rates` | ручной ввод курса на дату (`source: MANUAL`); на уже использованную дату — только новая запись, старая не меняется | **CEO** (v0.2: по `RBAC_MATRIX.md`; бухгалтеру — вопрос §26) |
| POST | `/fx-rates/sync` | запросить загрузку курса НБТ (фоновая задача) | CEO |

**v0.2. Настройка `accountant_self_close_limit`** (канон §9.4): строка-десятичная в TJS-эквиваленте, `"0.00"` — бухгалтер самостоятельно не закрывает ничего.
Изменяет только `CEO` со step-up 2FA; изменение журналируется в `audit`. Значение по умолчанию задаёт директор (до решения — `"0.00"`).
В `GET /settings/public` для `ACC` возвращается только признак `can_self_close: true|false`; само значение лимита бухгалтеру не раскрывается (вопрос §26).

---

## 4. `audit` — журнал аудита (AGENT-01)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/audit/events` | журнал: `actor`, `action`, `object_type`, `object_id`, `at`, `ip`, `diff`, `hash` | CEO |
| GET | `/audit/objects/{type}/{id}` | история конкретного объекта (в карточках — вкладка «История») | CEO * (v0.2: в `RBAC_MATRIX.md` доступа для остальных ролей нет; историю своей заявки они видят через `/payment-requests/{id}/timeline`) |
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
| GET | `/ledger/entries` | журнал проводок; фильтры: `account`, `date_from/to`, `project_id`, `counterparty_id`, `employee_id`, `payment_request_id`, `operation_type`, `is_historical`, `doc_confirmation`, `fiscal_year` (v0.2) | CEO |
| GET | `/ledger/entries/{id}` | проводка со строками, ссылка на исходный объект и на сторно | CEO |
| GET | `/ledger/accounts/{code}/turnover` | обороты и сальдо по счёту с аналитиками | CEO |
| GET | `/ledger/trial-balance?date=…` | оборотно-сальдовая ведомость, контроль сбалансированности | CEO |
| GET | `/periods?type=DAY|MONTH|YEAR` | периоды и статусы (`OPEN`, `CLOSED`, `REOPENED`) | CEO (v0.2: остальным ролям статус периода приходит признаком `period_open` в `/settings/public`) |
| GET | `/periods/{id}/close-check` | проверки перед закрытием: кассы, банки, подотчёт, незакрытые заявки, неподтверждённые операции, расхождения, корректировки | CEO |
| POST | `/periods/{id}/close` **$ ⚑** | закрыть период (блокирующие проверки → `422` с перечнем; незакрытые обязательства переносятся и показываются) | CEO |
| POST | `/periods/{id}/reopen` **⚑** | повторно открыть; `reason` обязателен | CEO |

Строка проводки в ответе:

```json
{ "account": "1020", "side": "DEBIT", "amount": "1000.00", "currency": "USD", "fx_rate": "10.92500000",
  "amount_base": "10925.00", "money_account_id": "…", "project_id": null, "payment_request_id": null }
```

Операция в закрытом периоде → `409 period_closed`. **Исключение (v0.3, решение №37):** признание расхода при проверке документа,
`fact_date` которого попадает в закрытый период, не отклоняется — проводка создаётся в текущем открытом периоде
(`entry_date` = дата проверки), `fact_date` сохраняется; ответ содержит `warnings: posted_in_current_period`.

**v0.3.** Проводка в ответе содержит `entry_date` (дата учёта) и `fact_date` (фактическая дата хозяйственной операции; для признания
расхода — подтверждённая дата получения товара или услуги, решение №27; иначе `null`). Фильтры журнала: `fact_date_from/to`.

**v0.2.** Проводка в ответе содержит `operation_type` (код из `ACCOUNTING_RULES.md`), `is_confidential`, `is_historical`,
`doc_confirmation` (`CONFIRMED`, `UNCONFIRMED`, `NOT_APPLICABLE`), `fiscal_year`, `status` (`POSTED`, `REVERSED`), `reversed_by_id`.
Проводки с `is_confidential: true` (затрагивают 1005, 1010, 2050, 2060, 3010) возвращаются только `CEO`.

---

## 7. `treasury` — счета, передачи, сверка, обмен, резервы (AGENT-02)

### 7.1. Денежные счета (v0.2)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/money-accounts` | список счетов, **видимых пользователю** | CEO *; CSH — своя офисная касса; ACC — свой подотчётный счёт и назначенные банковские счета **без баланса** |
| GET | `/money-accounts/{id}` | карточка | то же |
| POST | `/money-accounts` ; PATCH `/{id}` | создание / изменение (название, ответственный) | CEO ⚑ |
| POST | `/money-accounts/{id}/deactivate` | деактивация при нулевом остатке | CEO |
| GET | `/money-accounts/{id}/operations` | история операций счёта | CEO *; CSH — своя касса |
| POST | `/money-accounts/{id}/opening-balance` **$ ⚑** | **v0.2**: ввод **временного** начального остатка на 31.12.2026 (`operation_type: OPENING_PROVISIONAL`, Дт счёт Кт 3090). Запрещён, если источник остатков — историческая цепочка: `422 opening_source_conflict` (см. §24.2) | CEO |
| GET | `/treasury/summary` | общий остаток, свободно, резервы, в пути, по валютам | **только CEO** |

`money_account`: `id`, `name`, `kind`, `currency`, `responsible_user_id`, `employee_id?` (для `ACCOUNTABLE`),
`opening_balance`, `balance`, `last_reconciled_at`, `is_confidential`, `is_active`.

`kind` (канон §6a, §9.1):

| `kind` | Счёт канона | Кто видит |
|---|---|---|
| `CEO_ON_HAND` | 1005 «Деньги у генерального директора», по одному на валюту | **только CEO** |
| `HOME_CASH` | 1010 домашняя касса | **только CEO** |
| `OFFICE_CASH` | 1020 | CEO; CSH — своя |
| `BANK` | 1030 | CEO; ACC — назначенные, без остатка |
| `TRANSIT` | 1040, системный; создаётся и изменяется только сервером | CEO (чтение) |
| `ACCOUNTABLE` | 1100, по одному на сотрудника и валюту | CEO; сам сотрудник — свой |

Счета видов `CEO_ON_HAND` и `HOME_CASH` для остальных ролей не существуют: `404`, отсутствуют в списках, фильтрах,
автодополнении, поиске, отчётах, уведомлениях и в полях `from/to` передач — контрагентом передачи показывается
`{ "display": "Генеральный директор" }` без `id` и без `kind`.
Для `ACC` у банковских счетов поля `balance`, `opening_balance` отсутствуют.

**Резерв ведётся по фонду валюты компании, а не по счёту**: полей `reserved` / `available` у `money_account` нет.
Они возвращаются только в `/treasury/summary` и `/reservations/summary` в разрезе валюты.
`/treasury/summary` (только CEO): по каждой валюте — `balance_total` (1005 + 1010 + 1020 + 1030), разбивка по видам счетов,
`in_transit` (1040), `accountable` (1100), `reserved_funded`, `reserved_future_funding`, `free` (= `balance_total − reserved_funded`).

### 7.2. Передачи денег (v0.2)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/transfers` | список (свои: как отправитель или получатель) | CEO *; CSH own; ACC own |
| GET | `/transfers/{id}` | карточка | участники, CEO |
| POST | `/transfers` | создать (`CREATED`): `from`, `to`, `amount`, `currency`, `purpose`, `payment_request_id?`, `comment` | CEO, CSH, ACC (в рамках полномочий) |
| POST | `/transfers/{id}/send` **$** | отправитель подтверждает выдачу: `CREATED → SENT → AWAITING_CONFIRMATION` одной командой; Дт 1040 Кт счёт-источник | отправитель |
| POST | `/transfers/instant` **$** | **v0.2**: передача между счетами `CEO_ON_HAND` и `HOME_CASH` одним действием директора (обе стороны — он): сразу `RECEIVED`, без 1040. Другие пары счетов → `422 instant_transfer_not_allowed` | **CEO** |
| POST | `/transfers/{id}/confirm-receipt` **$** | получатель подтверждает сумму `received_amount` → `RECEIVED`; Дт получатель Кт 1040 | получатель |
| POST | `/transfers/{id}/report-discrepancy` **$** | получатель указывает иную сумму → `DISCREPANCY`, уведомление CEO; автоматического исправления нет | получатель |
| POST | `/transfers/{id}/resolve-discrepancy` **$ ⚑** | решение директора (через корректировку) | CEO |
| POST | `/transfers/{id}/cancel` | отмена до отправки (`CREATED` → `CANCELLED`) | создатель, CEO |

Стороны передачи: `from_money_account_id`, `to_money_account_id`. Подотчёт сотрудника — обычный `money_account` вида `ACCOUNTABLE`;
отдельного вида стороны нет.

Допустимые направления (по `kind`):

| Откуда → куда | Как проходит | Кто подтверждает |
|---|---|---|
| `CEO_ON_HAND ↔ HOME_CASH` | `/transfers/instant`, без 1040 | CEO, одно действие |
| `CEO_ON_HAND → OFFICE_CASH`, `HOME_CASH → OFFICE_CASH` | через 1040 | отправляет CEO, получает CSH (отправитель для него — «Генеральный директор») |
| `OFFICE_CASH → HOME_CASH`, `OFFICE_CASH → CEO_ON_HAND` | через 1040 | отправляет CSH, получает CEO |
| `CEO_ON_HAND / HOME_CASH / OFFICE_CASH ↔ BANK` | через 1040 | сторона банка — CEO либо назначенный ACC |
| `BANK ↔ BANK` | через 1040 | CEO |
| `OFFICE_CASH → ACCOUNTABLE` | выдача под отчёт (§9), через 1040 | CSH отправляет, сотрудник получает |
| `ACCOUNTABLE → OFFICE_CASH` | возврат (§9), через 1040 | сотрудник отправляет, CSH получает |

Прочие направления → `422 transfer_direction_not_allowed`. Со стороны `CEO_ON_HAND` и `HOME_CASH` обе команды выполняет `CEO`.
`SENT` — хранимое состояние канона (деньги физически переданы, проводка на 1040 сделана); команда `send` сразу после него
выставляет `AWAITING_CONFIRMATION`, оба перехода видны в истории передачи.

### 7.3. Ежедневная сверка кассы

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/cash-reconciliations?money_account_id=…` | история сверок | CEO *; CSH — своя касса |
| GET | `/cash-reconciliations/preview?money_account_id=…&date=…` | расчётные данные дня: остаток на начало, получено, выдано, оплаты, возвраты, обмен, расчётный остаток | CEO; CSH — своя касса |
| POST | `/cash-reconciliations` **$** | фиксация: `money_account_id`, `date`, `actual_balance` (по каждой валюте), `explanation?` | CSH (офисная), CEO (1005, домашняя и любая) |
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
| GET | `/reservations?status=ACTIVE` | резервы по заявкам: сумма, валюта, остаток резерва, `status` (`ACTIVE`, `RELEASED`), `funding_mode` (`FUNDED` / `FUTURE_FUNDING`) | CEO |
| GET | `/reservations/summary` | **v0.2**: остаток / резерв обеспеченный / необеспеченные обязательства / свободно — **по валютам** (фонд компании); по счетам резерв не ведётся | CEO |

Резервы создаются и освобождаются только командами заявок (утверждение, оплата, отмена). Ручного API нет.
**v0.3 (решение №6, сверено с `LEDGER_IMPLEMENTATION_NOTES.md`).** Резерв ведётся по фонду валюты компании; в ресурсе резерва счёта нет
(`money_account_id` в схеме — справочное поле и в API не возвращается). Свободные средства (`free`) видит только `CEO`.
Остальным ролям перед оплатой доступен только `GET /money-accounts/{id}/sufficiency?amount=…&currency=…` → `{"sufficient": true|false}`
без сумм и остатков (сервис `treasury.has_sufficient_funds`); доступность этого сигнала бухгалтеру — открытый вопрос 11, до решения
эндпоинт отвечает только `CEO` и `CSH` по своей кассе.
`funding_mode: "FUTURE_FUNDING"` — обязательство с будущим финансированием (не обеспечено наличными).

---

### 7.6. Фактический API `treasury` и расхождения с контрактом (v0.5)

**Сверено с кодом `backend/apps/treasury/api` (`urls.py`, `views.py`, `serializers.py`) и `selectors.py`; экраны P-020…P-036 проверены в браузере против настоящего backend (`frontend/scripts/e2e-real.sh`), кроме обмена валют (экран есть, прогона против backend нет).** Где таблицы §7.1–7.5 отличаются от перечисленного, действует код.

Маршруты, которыми пользуется клиент: `GET|POST /money-accounts`, `GET /money-accounts/{id}`, `GET /money-accounts/{id}/operations`, `POST /money-accounts/{id}/opening-balance`, `GET /treasury/summary`, `GET /reservations`, `GET|POST /transfers`, `POST /transfers/instant`, `GET /transfers/{id}`, `POST /transfers/{id}/send|confirm-receipt|report-discrepancy|cancel`, `GET|POST /cash-reconciliations`, `GET /cash-reconciliations/preview`, `GET|POST /fx-exchanges`, `POST /fx-exchanges/quote`.

| № | Расхождение | Как поступает клиент | Кому |
|---|---|---|---|
| 1 | **Нарушение канона «закрытое = 404»:** `GET /treasury/summary`, `GET /reservations` (и остальные маршруты с `IsCEO`) отвечают не-CEO `403`, а не `404`. Данных в ответе нет | страницы `/money`, `/reservations` и др. для не-CEO отвечают 404 на уровне frontend | AGENT-01 / AGENT-02 |
| 2 | Списки — `limit`/`offset` (предел 200) без `next_cursor`/`prev_cursor` из §1.5 | запрашивает `limit=200`, вторая страница не показывается | AGENT-02 |
| 3 | `balance_total` в сводке — сумма счетов фонда **без денег в пути**; при отправленной и не подтверждённой передаче «остаток» уменьшается, а `in_transit` показывается отдельной строкой | показывает обе величины рядом; сумму сам не считает | AGENT-02, вопрос директору: что считать «общим денежным остатком» |
| 4 | Нет фильтра счетов по виду и нет справочника получателей для сотрудника: кассир и бухгалтер передают деньги только директору (`to_ceo=true`), счёт зачисления директор выбирает при подтверждении (`to_money_account_id`) | форма сотрудника показывает получателя «Генеральный директор» без выбора | — (строже контракта) |
| 5 | `confirm-receipt` принимает только полную сумму; меньшая — только `report-discrepancy` (`received_amount` < отправленного); излишек не принимается | две отдельные команды в интерфейсе | — |
| 6 | `resolve-discrepancy` требует `adjustment_id` модуля корректировок, которого ещё нет | команды в интерфейсе нет, показано пояснение | AGENT-02 |
| 7 | Не реализованы: `PATCH`/деактивация счёта, `explain`/`request-adjustment` сверки, `/fx-revaluations`, курсы валют (`/fx-rates`), заголовок `Idempotent-Replay`; step-up для денежных команд сервер не требует | экраны P-032 «Курсы валют» и переоценка — заглушки | AGENT-02 / AGENT-01 |
| 8 | Стороны передачи — объекты `from`/`to`: `{id, display, kind}`; конфиденциальная сторона для не-CEO — только `{"display": "Генеральный директор"}` | показывает `display`; виды счетов директора в клиентском коде не перечисляются | — |
| 9 | Журнал счёта отдаёт код `operation_type` и описание на русском; локализованных названий операций нет | показывает код операции | AGENT-02 |
| 10 | Бухгалтеру банковский счёт отдаётся без `balance`, его журнал — `404` | остаток и журнал не показываются | — |
| 11 | Совпавшая сверка закрывает день по счёту: дальнейшие операции этой датой отклоняются (`PeriodClosed`) | после совпавшей сверки показывается текст «день по счёту закрыт» | — |

Деньги и курсы во всех ответах `treasury` — строки Decimal (проверено в e2e-real: `"amount": "1500.50"`).

## 8. `requests` — финансовые заявки (AGENT-03, канон §10.1)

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

Поля: `number`, `date`, `initiator_id`, `responsible_id`, `project_id?`, `expense_category_id`, `budget_item?` (включая `LABOR`, решение №8), `purpose`,
`supplier_id?`, `currency`, `requested_amount`, `approved_amount`, `due_date`, `priority` (`LOW`, `NORMAL`, `HIGH`, `URGENT`),
`approval_status`, `payment_status`, `document_status`, `is_closed`, `closed_at`, `closed_by`, `recurring_schedule_id?`, `version`.

Позиция: `product_id?`, `name`, `manufacturer`, `model`, `quantity`, `unit`, `unit_price`, `total`.

Блок `totals` (рассчитывается сервером; UI ничего не пересчитывает):

```json
"totals": {
  "approved": "30000.00", "issued_accountable": "22000.00", "paid": "22000.00",
  "expense_recognized": "18000.00",
  "documents_pending_verification": "4000.00",
  "paid_without_verified_documents": "4000.00",
  "recognized_unpaid": "0.00",
  "refunded": "0.00",
  "remaining_to_pay": "8000.00", "to_return": "0.00",
  "reserved": "8000.00", "over_limit": "0.00"
}
```

**v0.3** (решения №2, №27, №37 — расход признаётся **после проверки** подтверждающего документа, с фактической датой операции):

| Поле | Смысл | Счёт |
|---|---|---|
| `approved` | утверждено директором | — |
| `paid` | деньги ушли по заявке (за вычетом возвратов) | — |
| `expense_recognized` | расход признан: только по **проверенным** документам | обороты 5010 / 5020 / 6010 / 1500 |
| `documents_pending_verification` | сумма зарегистрированных, но ещё не проверенных документов; **расходом не является** | — (проводок нет) |
| `paid_without_verified_documents` | оплачено, проверенного документа нет — аванс поставщику, **не расход** | сальдо 1210 |
| `recognized_unpaid` | расход признан, не оплачено — долг поставщику | сальдо 2010 |
| `refunded` | возвращено поставщиком | — |

Тождество, проверяемое сервером: `expense_recognized = paid − paid_without_verified_documents + recognized_unpaid`
(в примере: 22 000 − 4 000 + 0 = 18 000). Документ на оставшиеся 4 000 зарегистрирован, но ещё не проверен:
он показан в `documents_pending_verification` и до проверки расходом не является, а оплата остаётся авансом на 1210.
Прежние поля `documented` / `undocumented` / `paid_without_documents` / `returned` из контракта исключены.

Для `REQ` и `ENG` из `totals` возвращаются только `approved`, `paid`, `remaining_to_pay`; поля `reserved`, сведения о кассах-источниках и бюджете отсутствуют.
Заявка также возвращает `close_mode` (`ACCOUNTANT_SELF`, `CEO`) после закрытия и `can_self_close` (для `ACC`) — может ли бухгалтер закрыть её сам (§8.2).

### 8.2. Команды

| POST `/payment-requests/{id}/…` | Переход / действие | Роли |
|---|---|---|
| `submit` | `DRAFT`/`RETURNED` → `SUBMITTED`; уходит непосредственно директору | инициатор |
| `withdraw` | `SUBMITTED` → `DRAFT` (до решения) | инициатор |
| `approve` **$ ⚑** | → `APPROVED`; тело: `approved_amount`, `fund_currency?` (**v0.3, решение №6**: только валюта фонда; счёт при утверждении не указывается, касса оплаты назначается отдельной командой `assign` и резерв не привязывает), `allow_unfunded?`, `allow_budget_overrun?`, `comment`. Автоматически создаёт резерв | **CEO** |
| `return` | → `RETURNED` с замечаниями | CEO |
| `reject` | → `REJECTED`, `reason` | CEO |
| `cancel` **$** | → `CANCELLED`; освобождает неиспользованный резерв; запрещено при невозвращённых суммах | CEO; инициатор — только до утверждения |
| `request-additional-approval` | запрос увеличения утверждённой суммы: `amount`, `reason` | ACC, инициатор |
| `approve-additional` **$ ⚑** | утверждение увеличения (до-резервирование) | CEO |
| `assign` | назначить ответственного бухгалтера / кассу оплаты | CEO |
| `payments` **$** | зарегистрировать оплату (см. 8.3) | CSH, ACC (назначенные), CEO |
| `supplier-refunds` **$** | возврат от поставщика: `amount`, `received_by` — деньги попадают подотчётному лицу и подлежат возврату кассиру; автоматическое использование на другую закупку запрещено | ACC, CSH, CEO |
| `submit-for-verification` | документы собраны → очередь проверки | ACC |
| `documents/{doc_id}/verify` **$** | **v0.3 (решение №37)**: проверка **конкретного документа**; тело `result` (`VERIFIED` / `DISCREPANCY`), `received_on`, `comment`. `VERIFIED` в той же транзакции признаёт расход (см. 8.4). Проверки на уровне заявки нет | CEO; ACC — свои и назначенные заявки, **кроме документов по оплатам, которые он провёл сам** (строгий вариант до решения вопроса 43 → `422 self_verification_forbidden`) |
| `documents/{doc_id}/reject` | **v0.3**: отклонить документ: `reason`; документ получает статус `REJECTED`, расход не признаётся, сумма уходит из `documents_pending_verification` | те же, что `verify` |
| `resolve-discrepancy` | решение по расхождению | CEO |
| `close-check` (GET) | что мешает закрытию: недостающие документы, непогашенный подотчёт, расхождения, оплата без проверенных документов (сальдо 1210), документы на проверке, AI-проверка недоступна, **заявка выше лимита самостоятельного закрытия** (`requires_ceo: true`) | ACC, CEO |
| `close` **$** | закрытие; блокируется при `missing_required_documents`, `unreturned_accountable_funds`, `unresolved_discrepancy`, `paid_without_verified_documents_outstanding`. **v0.2**: для `ACC` дополнительно — сумма заявки в TJS-эквиваленте ≤ `accountant_self_close_limit`, `document_status = VERIFIED`, нет `over_limit` и превышения бюджета; иначе `422 self_close_limit_exceeded` (в ответе нет значения лимита, только «закрывает генеральный директор») | ACC (в пределах лимита, OL-10), CEO | **v0.3 (решение №7)**: начальное значение `accountant_self_close_limit` = 0 TJS, поэтому `can_self_close` для `ACC` всегда `false` и все заявки закрывает `CEO`, пока директор не изменит настройку.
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
  "source_money_account_id": "…",
  "amount": "10000.00", "currency": "TJS",
  "payment_method": "CASH",
  "recipient_supplier_id": "…",
  "performed_outside_platform": false,
  "comment": ""
}
```

- **v0.2**: `source_money_account_id` — счёт вида `OFFICE_CASH`, `BANK` (кассир, назначенный бухгалтер), `ACCOUNTABLE` (бухгалтер из своего подотчёта), `CEO_ON_HAND` / `HOME_CASH` (только CEO).
- **v0.3**: оплата расход не признаёт никогда; расход появляется только после проверки документа (8.4). **v0.2**: оплата сама по себе расход не признаёт. Если к оплате не привязан подтверждающий документ, она учитывается как аванс поставщику (Дт 1210) и ответ содержит `warnings: paid_without_document`. Необязательное поле `document_id` позволяет одной операцией зарегистрировать оплату и признать расход (покупка за наличные с чеком).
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

### 8.4. Документы заявки и признание расхода (v0.3, решения №2, №27, №37)

Отдельной команды признания расхода **нет** (прежняя `recognize-expense` исключена). Порядок:

1. **Регистрация документа** — `POST /payment-requests/{id}/documents` **$**: `document_id` (загруженный файл, §5), `doc_type`,
   `amount`, `currency`, `document_date`, `received_on?`, `supplier_id?`, `payment_id?`. Проводок не создаёт; документ получает
   статус `PENDING_VERIFICATION`, сумма попадает в `documents_pending_verification`.
2. **Проверка документа** — `POST /payment-requests/{id}/documents/{doc_id}/verify` **$**:

```json
{ "result": "VERIFIED", "received_on": "2027-01-16", "comment": "" }
```

- `VERIFIED` — в той же транзакции сервер признаёт расход: проводка Дт расход (5010 / 5020 / 6010 / 1500) Кт 2010 с
  `fact_date = received_on` (подтверждённая дата получения, решение №27) и автоматический зачёт аванса в пределах заявки и
  поставщика (Дт 2010 Кт 1210). В ответе — обновлённая заявка с `totals` и созданное признание.
- `DISCREPANCY` — расход не признаётся, `document_status` заявки → `DISCREPANCY`, решение — `resolve-discrepancy` (CEO).
- Период `fact_date` закрыт → проводка в текущем открытом периоде, `fact_date` сохраняется, `warnings: posted_in_current_period` (не `409`).
- Документ должен подтверждать получение товара или услуги (`confirms_receipt: true`: накладная, акт, чек с товаром). Договор и счёт расход не признают → `422 document_does_not_confirm_receipt`.
- Одно распределение документа признаётся один раз (`409 already_recognized`); сумма ≤ суммы распределения (`422 recognition_exceeds_document`).
- Признание расхода без документа решением директора не публикуется (вопрос 38 открыт).

Ресурс документа заявки: `id`, `doc_type`, `amount`, `currency`, `document_date`, `received_on`, `fact_date` (заполняется при проверке),
`verification_status` (`PENDING_VERIFICATION`, `VERIFIED`, `DISCREPANCY`, `REJECTED`), `verified_by`, `verified_at`, `registered_by`.

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/payment-requests/{id}/documents` | документы заявки со статусом проверки | по правам на заявку |
| GET | `/payment-requests/{id}/expense-recognitions` | признания расхода по заявке: документ, сумма, `fact_date`, `entry_date`, кто и когда проверил, зачтённый аванс | по правам на заявку |
| GET | `/expense-recognition/summary?project_id=…&supplier_id=…` | показатели расхода (§8.1), включая документы на проверке, в разрезе проекта, категории, поставщика, ответственного; давность оплат без документов | CEO; ACC — по своим заявкам |

Точные имена таблиц и проводки — `DATABASE_SCHEMA.md` §7a и `ACCOUNTING_RULES.md` (владельцы AGENT-01, AGENT-02); здесь — контракт для интерфейса.

---

### 8.5. Фактический API, которым пользуются экраны заявок, дебиторки, истории и справочников (сверено с кодом 11.12.2026)

Сверено с `backend/apps/{requests,receivables,ledger,treasury,expenses,identity}/api` после слияния интеграционной ветки; экраны проверены в браузере против настоящего backend (`frontend/scripts/e2e-real.sh`).

| № | Факт или расхождение | Как поступает клиент | Кому |
|---|---|---|---|
| 1 | `PATCH /payment-requests/{id}` — только инициатор и только `DRAFT`/`RETURNED`, иначе `409 not_editable` (в том числе для CEO по чужой заявке). Строка карты страниц «P-042 только CEO» была ошибкой документа, исправлена | экран правки P-042 открыт ролям-инициаторам; ссылка «Изменить» видна только автору | — |
| 2 | Запрос увеличения суммы приходит полем `additional_approval_request: {new_amount, reason, requested_by, requested_at}` (ключ `new_amount`, не `amount`) | читает `new_amount` | AGENT-03 — привести описание в §8.2 |
| 3 | Исправление операции заявки: `POST /payment-requests/{id}/corrections {kind: PAYMENT/REFUND/RECOGNITION, operation_id, reason}` → `201 {adjustment_id, number, status}`. Директор — по любой операции, кассир и бухгалтер — только по своей; заявителю `404`; закрытая заявка — `409 request_closed`. Номер проводки не-директору не раскрывается | кнопка «Запросить корректировку» у оплаты и у признанного расхода; ссылка на созданную корректировку. Для возврата поставщика (`REFUND`) кнопки пока нет | — |
| 4 | Сторно выполняет утверждение директора в `/adjustments/{id}/approve` одной транзакцией с пересчётом заявки; в ответах появляются `is_reversed` (оплата, возврат) и `recognition_reversed` (документ). Список признаний — `GET /payment-requests/{id}/expense-recognitions` (CEO, CSH, ACC) | признаки показаны значками в истории оплат и документов | — |
| 5 | `submit-for-verification` требует хотя бы один документ «на проверке», иначе `409 no_documents_to_verify` | текст отказа сервера показан под кнопкой | — |
| 6 | `GET /receivables` отдаёт `overdue`, `receivable_not_due`, `receivable_due_date_undefined`, `oldest_overdue_due_date`, `days_overdue`; фильтр `?overdue=true` | три величины показаны раздельно, просрочкой считается только `overdue` | — |
| 7 | `stage_id` в `POST /customer-receipts` и `POST /work-acceptances` необязателен; этапы берутся из `GET /contracts/{id}` | выбор этапа появляется после выбора договора | — |
| 8 | `/history/*` и `/fx-revaluations*` — только CEO, остальным `404`; `PUT /history/reconciliation` и `POST /fx-revaluations` требуют свежий второй фактор | экраны P-163, P-164, P-033 только у директора; замена источника остатков и утверждение проводки сверки в интерфейс не выведены | AGENT-02 |
| 9 | Нет API для страниц T1: журнал проводок и план счетов (AGENT-02); журнал аудита, история входов пользователя, валюты, резервные копии, блокировка экрана (AGENT-01); ресурсы оплаты и документа (AGENT-03 / AGENT-01); импорт (AGENT-05); уведомления и поиск | страницы остаются заглушками, перечень — `docs/UI_PAGE_MAP.md` п. 20 | владельцы модулей |

## 9. `accountable` — подотчётные средства (AGENT-03, канон §10.1)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/accountable/balances` | остатки по сотрудникам и валютам | CEO *; ACC — только свой; CSH — выданное им и возвращённое ему |
| GET | `/accountable/employees/{id}` | карточка: получено, оплачено, расход признан, оплачено без документов, возвращено, к обязательной сдаче кассиру, остаток, сроки (v0.2) | CEO; сам сотрудник |
| GET | `/accountable/employees/{id}/operations` | движение | CEO; сам сотрудник |
| POST | `/accountable/issues` **$** | выдача под отчёт (создаёт передачу `OFFICE_CASH → ACCOUNTABLE` через 1040; счёт `ACCOUNTABLE` сотрудника в нужной валюте создаётся сервером при первой выдаче): `employee_id`, `amount`, `currency`, `payment_request_ids[]`, `purpose`, `report_due_date` | CSH, CEO |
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
| GET | `/projects` | список | CEO — полные карточки; ACC, ENG, REQ — **сокращённый справочник** (`id`, `name`, `code`, `status`) для выбора в формах |
| POST | `/projects` ; PATCH `/{id}` | создание / изменение | **CEO** |
| GET | `/projects/{id}` | финансовая карточка | CEO |
| GET | `/projects/{id}/finance` | договор, план/факт поступлений, бюджет, расходы, резервы, задолженность, себестоимость, результат, рентабельность | CEO |
| POST | `/projects/{id}/activate` , `/suspend` , `/resume` , `/complete` , `/cancel` | смена статуса проекта (v0.2, канон §6a): `PLANNED → ACTIVE`, `ACTIVE → SUSPENDED`, `SUSPENDED → ACTIVE`, `ACTIVE → COMPLETED`, `PLANNED/ACTIVE/SUSPENDED → CANCELLED`; `complete` и `cancel` отклоняются (`409`) при незакрытых заявках, активных резервах или непогашенной задолженности по проекту — ответ перечисляет препятствия. Поле карточки — `status` | CEO |
| GET, POST | `/projects/{id}/contracts[/{cid}]` | договоры: стоимость, валюта, условия оплаты | CEO |
| PATCH | `/projects/{id}/contracts/{cid}` | изменение договора **только до первой операции** по нему (поступление, приёмка работ, утверждённая заявка); после — `409 contract_has_operations` (v0.2) | CEO |
| GET, POST | `/contracts/{cid}/amendments` **⚑** | дополнительное соглашение (v0.2): новая запись с `effective_date`, новой стоимостью/условиями/этапами и основанием; исходный договор не правится, история версий сохраняется | CEO |
| GET, POST, PATCH | `/contracts/{cid}/stages[/{sid}]` | этапы: `amount`, `stage_type`, `due_condition`, `due_days`, `due_date` (v0.2; `stage_type`: `ADVANCE`, `MILESTONE`, `FINAL`; `due_condition`: `FIXED_DATE`, `AFTER_SIGNING`, `AFTER_ACCEPTANCE` — нужны для расчёта просрочки) | CEO |
| GET | `/projects/{id}/budget` | версии бюджета со `status` (`DRAFT`, `APPROVED`, `SUPERSEDED`) и `warn_threshold_pct` (порог предупреждения, настраивается CEO; по умолчанию — из настроек компании); строки по `budget_item`: `planned`, `expense_recognized`, `paid_without_documents`, `reserved`, `committed_total`, `remaining`, `used_percent`, `limit_state` (`NORMAL`, `WARNING`, `EXCEEDED`) (v0.2) | CEO |
| POST | `/projects/{id}/budget/versions` | новая версия (черновик) | CEO |
| POST | `/projects/{id}/budget/versions/{vid}/approve` **⚑** | утверждение бюджета | CEO |
| GET, POST | `/project-funding-allocations` **$** | межпроектное финансирование: `source_project_id?`, `target_project_id?` / `target: ADMINISTRATIVE`, `amount`, `basis`, `decision_note` — управленческая аналитика источника денег, **доходы/расходы проектов не меняет** | CEO |

`budget_item`: `LABOR` (решение №8), `EQUIPMENT`, `MATERIALS`, `INSTALLATION`, `SUBCONTRACTORS`, `TRANSPORT`, `MEALS`, `TRAVEL`, `EQUIPMENT_RENTAL`, `OTHER`.
Статья `LABOR` утверждена решением директора №8 и реализована в коде.

**v0.4 — фактические маршруты в коде AGENT-03 (`backend/apps/projects/api`), которыми пользуется клиент.** Где они отличаются от таблицы выше, действует код:

| Таблица выше | В коде |
|---|---|
| `GET /projects` — сокращённый справочник для ACC, ENG, REQ | `GET /projects` — только CEO (остальным `404`); для форм — `GET /projects/lookup` (все роли, только `id`, `name`) |
| `/projects/{id}/contracts/{cid}`, `PATCH` | `GET, PATCH /contracts/{cid}`; создание — `POST /projects/{id}/contracts` |
| `GET, POST, PATCH /contracts/{cid}/stages[/{sid}]` | только `POST /contracts/{cid}/stages`; этапы читаются в составе договора (`stages`, `amendments`, `effective_amount`) |
| `GET /projects/{id}/budget`, `POST …/budget/versions`, `…/versions/{vid}/approve` ⚑ | `GET, POST /projects/{id}/budgets` (тело `lines: [{budget_item, amount}]`, `warn_threshold_pct?`), `GET, PATCH /budgets/{id}` (только черновик), `POST /budgets/{id}/approve` — свежий код **не** требуется |
| `committed_total` в `/projects/{id}/finance` | `GET /projects/{id}/budget-status` → `{"budget_id","version","warn_threshold_pct","items":[{"budget_item","limit","occupied","available","state"}]}`, `state`: `OK`, `WARN`, `EXCEEDED`; `GET, POST /projects/{id}/budget-overruns` — разрешения директора на превышение |
| `/projects/{id}/finance` (договор, поступления, задолженность, себестоимость, результат, рентабельность) | **T1-часть реализована 13.12.2026 (D-39)**: бюджет, расходы и резервы по статьям — схема ниже; договор/поступления/задолженность/себестоимость/результат — T2 |
| `/project-funding-allocations` | не реализовано (T2) |

**`GET /projects/{id}/finance` (T1, D-39; только CEO, остальным и чужой компании — `404` как у несуществующего проекта; только чтение).** Все суммы — строки Decimal в TJS (валютные заявки — по курсу утверждения и `amount_base` операций), формула занятости — `FINANCIAL_MODEL.md` п. 7.3; `occupied`, `available`, `state` совпадают с проверкой лимита при утверждении заявки (одна функция `projects.services.occupancy`).

```json
{"project_id": "uuid", "currency": "TJS", "budget_id": "uuid|null", "budget_version": 1, "warn_threshold_pct": 80,
 "items": [{"budget_item": "MATERIALS", "has_budget_line": true,
            "limit": "50000.00", "occupied": "30000.00", "available": "20000.00", "overrun": "0.00",
            "state": "OK|WARN|EXCEEDED",
            "approved": "30000.00", "paid": "12000.00", "expense_recognized": "10000.00",
            "documents_pending_verification": "0.00", "paid_without_verified_documents": "2000.00",
            "recognized_unpaid": "0.00", "reserved": "18000.00", "recognized_without_request": "0.00",
            "requests_count": 1,
            "breakdown": {"expense_recognized": "10000.00", "paid_without_verified_documents": "2000.00",
                          "approved_not_executed": "18000.00"}}],
 "totals": {"limit": "…", "occupied": "…", "available": "…", "approved": "…", "paid": "…",
            "expense_recognized": "…", "documents_pending_verification": "…",
            "paid_without_verified_documents": "…", "recognized_unpaid": "…", "reserved": "…",
            "recognized_without_request": "…"}}
```

Поля строки: `approved` — Σ действующих утверждённых сумм открытых заявок (A); `paid` — чистая оплата (N, с возвратами и сторно); `expense_recognized` — признано по проверенным документам (E, решение №37); `documents_pending_verification` — документы на проверке (расходом не являются); `paid_without_verified_documents` — сальдо 1210 по заявкам; `recognized_unpaid` — сальдо 2010 по заявкам; `reserved` — активные резервы (`treasury_reservation`); `recognized_without_request` — признанные расходы без заявки (п. 7.3, шаг 8: зарплата `LABOR`); `breakdown` — раскладка п. 7.3, в сумме равна `occupied`. Статья показывается, если есть строка бюджета, заявки или расход без заявки.

Списки отвечают `{"results": [...]}` без курсора. Изменяющие `POST` требуют `Idempotency-Key` (иначе `400 idempotency_key_required`). Суммы — строки Decimal.

**v0.2.** Статус проекта: `PLANNED`, `ACTIVE`, `SUSPENDED`, `COMPLETED`, `CANCELLED`. Проекты, договоры, этапы, бюджет и бюджетный контроль
входят в волну T1 (канон §9.5); `/projects/{id}/finance` в T1 возвращает расходы, резервы и бюджет, а себестоимость, результат и рентабельность — с T2.
«Занято по бюджету» (`committed_total`) считается **только** по формуле `FINANCIAL_MODEL.md` п. 7.3 (канон §9.7: по каждой заявке — наибольшее из «утверждено», «оплачено», «признано»; предложение, ждёт директора). Контракт собственной формулы не задаёт; `expense_recognized`, `paid_without_documents`, `reserved` — справочные составляющие.
Выручка (4010) возникает только из операции приёмки работ `POST /work-acceptances` модуля `receivables` (§13, канон §6a и §9.7); в `projects` команды приёмки нет.

---

## 12. `counterparties` — заказчики и поставщики (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/customers` ; GET `/customers/{id}` | заказчики | CEO |
| POST | `/customers` ; PATCH `/customers/{id}` | создание / изменение | CEO |
| GET | `/suppliers` | поставщики | CEO — полностью; ACC — карточки без общей задолженности (кроме назначенных к оплате); REQ, ENG, CSH — справочник (`id`, `name`) |
| POST | `/suppliers` | создание (с проверкой дубликатов по названию/ИНН) | CEO, ACC |
| PATCH | `/suppliers/{id}` | изменение | **CEO** (v0.2: по `RBAC_MATRIX.md` бухгалтер только читает и создаёт; вопрос §26) |
| GET | `/suppliers/{id}/statement` | закупки, накладные, авансы, оплаты, задолженность, просрочка, проекты | CEO |
| POST | `/…/{id}/deactivate` | деактивация | CEO |

**v0.4 — по коду AGENT-03 (`backend/apps/counterparties/api`).** `GET /suppliers` и `GET /suppliers/{id}` — только CEO и ACC (остальным `404`); для форм — `GET /suppliers/lookup` (все роли, только `id`, `name`). `POST /suppliers` — CEO, ACC; `PATCH` — CEO. Заказчики — только CEO. Повтор названия — `409 name_already_exists`. `/suppliers/{id}/statement` и `deactivate` не реализованы (деактивация — `PATCH is_active`).

---

## 13. `receivables` — поступления от заказчиков, дебиторка (AGENT-03)

**Все эндпоинты раздела — только `CEO`.** Для остальных ролей ресурсы не существуют (`404`).

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/customer-receipts` ; `/customer-receipts/{id}` | список / карточка |
| POST | `/customer-receipts` **$** | регистрация: `customer_id`, `project_id`, `contract_id`, `stage_id?`, `kind` (`ADVANCE`, `PARTIAL`, `STAGE`, `FINAL` — канон §9.7; `REFUND` присваивается только командой `/customer-refunds`), `amount`, `currency`, `fx_rate?`, `money_account_id` — счёт зачисления вида `CEO_ON_HAND` (наличные получил директор — v0.2, канон §9.1), `HOME_CASH`, `OFFICE_CASH` или `BANK`; `method` (`CASH`, `BANK`), `received_at`. Аванс: Дт деньги Кт 2020 — обязательство, не доход. **№82:** `allocations[] {target: RECEIVABLE|ADVANCE, contract_id, work_acceptance_id?, amount}` — сумма равна `amount`; при открытом долге без распределения `422 allocation_required`; `contract_id` необязателен, если есть `allocations`; прочие коды: `allocation_sum_mismatch`, `allocation_exceeds_receivable`, `kind_mismatch`, `invalid_allocation`; валютное погашение — по балансовой стоимости с курсовой разницей 4030/6050 |
| GET | `/customer-receipts/allocation-summary?customer_id=&currency=` | сводка перед регистрацией (№82): договоры, дебиторка, открытые приёмки, сальдо авансов, `allocation_required` | **CEO** |
| POST | `/customer-refunds` **$ ⚑** | возврат заказчику |
| GET | `/work-acceptances` ; `/work-acceptances/{id}` | приёмки работ (v0.2) |
| POST | `/work-acceptances` **$ ⚑** | приёмка работ (v0.2, канон §9.7): `contract_id` (обязателен), `stage_id?`, `amount`, `accepted_on`, `document_id?` (акт выполненных работ), `comment`. Проводка Дт 1200 Кт 4010 — единственный источник выручки. **Автозачёт аванса:** в той же транзакции доступный аванс по договору зачитывается в счёт принятых работ (Дт 2020 Кт 1200) в пределах суммы приёмки и доли зачёта из договора; ответ содержит `advance_offset_amount`, `receivable_after` |
| POST | `/customer-advances/{id}/offset` **$ ⚑** | **ручной** зачёт аванса (Дт 2020 Кт 1200) — только для исключений, когда автозачёт не применён или применён частично (другой договор заказчика, изменение доли зачёта); обязательна `reason` |
| GET | `/receivables` | по заказчикам/договорам: стоимость договора, авансы получены, принято работ, зачтено, к оплате, **просрочено**, остаток договора |
| GET | `/receivables/aging` | просрочка по срокам (0–30, 31–60, 61–90, 90+) |
| GET, POST, PATCH | `/expected-receipts[/{id}]` | плановые поступления для платёжного календаря: `probability` (`CONFIRMED`, `FORECAST`) |

**Контракт распределения поступления (№82, для окна M-071).**

1. Сводка перед регистрацией — `GET /customer-receipts/allocation-summary?customer_id=<uuid>&currency=TJS` (валюта по умолчанию `TJS`; прочим ролям 404). Ответ:
   `{customer_id, currency, total_receivable, total_advance_balance, allocation_required: bool, contracts: [{contract_id, number, project_id, project_name, currency, contract_amount, receivable, advance_balance, open_acceptances: [{work_acceptance_id, number, accepted_on, amount, open_amount, due_date, is_overdue}]}]}`. Суммы — строки с двумя знаками.
2. Регистрация — `POST /customer-receipts` (заголовок `Idempotency-Key`): `{kind, amount, currency?, fx_rate?, money_account_id, received_on?, comment?, contract_id?, stage_id?, allocations: [{target: "RECEIVABLE", contract_id | work_acceptance_id, amount}, {target: "ADVANCE", contract_id, amount}]}`. Плоского поля `allocation {to_receivable, to_advance}` нет: окно строит список по строкам сводки (на каждый договор — погашение и/или аванс; приёмку можно указать точно).
3. Ответ `201` (повтор ключа — `200` с тем же `id`): поля поступления плюс `allocations: [{target, contract_id, project_id, work_acceptance_id|null, amount}]`.
4. Ошибки (`422`, кроме указанного): `allocation_required` — у заказчика открытый долг, распределение не передано; `allocation_sum_mismatch` — сумма строк ≠ `amount`; `allocation_exceeds_receivable` — погашение больше долга по договору или неоплаченной части приёмки (в т. ч. при одновременной регистрации); `kind_mismatch` — вид `ADVANCE` со строкой `RECEIVABLE`; `invalid_allocation` — договор/приёмка другого заказчика или неверный `target`; `currency_mismatch`; `fx_rate_required`; `400 validation_error` — нет ни `contract_id`, ни `allocations`. Валютная дебиторка гасится по балансовой стоимости, курсовая разница 4030/6050 — в той же проводке.


Просроченной считается только сумма с наступившим сроком по условиям договора, а не вся неоплаченная стоимость договора.

---

## 14. `payables` — закупки в долг, кредиторка (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/supplier-invoices` | накладные/счета поставщиков | CEO *; ACC — свои и назначенные |
| POST | `/supplier-invoices` **$** | накладная поставщика (закупка в долг): `supplier_id`, `project_id?`, `expense_category_id`, `budget_item?`, `items[]`, `amount`, `currency`, `due_date`, `document_id`, `received_on`, `payment_request_id?` → признание расхода по документу: Дт 5010/6010/1500 Кт 2010 (v0.2: тот же механизм, что §8.4; ранее выданный аванс зачитывается Дт 2010 Кт 1210) | ACC (назначенные), CEO |
| GET | `/supplier-invoices/{id}` | карточка с погашениями | по правам |
| POST | `/supplier-invoices/{id}/payments` **$** | погашение (частичное) через утверждённую заявку: Дт 2010 Кт деньги — **расход повторно не признаётся** | ACC (назначенные), CSH, CEO |
| POST | `/supplier-advances` **$** | аванс поставщику по утверждённой заявке (Дт 1210); v0.2: любая оплата без подтверждающего документа учитывается так же | ACC, CSH, CEO |
| GET | `/supplier-advances` | оплачено без документов (сальдо 1210) по поставщикам и заявкам, давность | CEO; ACC — свои |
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
| POST, PATCH | `/employees[/{id}]` | карточка: `pay_scheme` (`FIXED_MONTHLY`, `DAILY_RATE`, `PIECEWORK`, `COMBINED`), подразделение | CEO; ACC — предложение изменений |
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
| POST | `/payroll-sheets/{id}/refresh` | пересчёт черновика по текущим табелям и ставкам (№83) | ACC, CEO |
| GET | `/payroll-sheets/{id}/history` | история изменений и утверждений ведомости (№83) | ACC, CEO |
| GET | `/payroll-settings` ; PUT | предел удержания `withholding_limit_percent` (NULL = не задан), PUT: `withholding_limit_percent`, `reason` (№84) | чтение ACC, CEO; запись **CEO** |
| GET | `/employees/{id}/accountable-debt` | долг сотрудника по подотчёту по заявкам (TJS) (№84) | ACC, CEO |
| GET | `/payroll-sheets/{id}/withholdings` ; POST **$** | удержания по ведомости; запрос: `employee_id`, `payment_request_id`, `amount`, `basis`, `file_ids[]` (обязательно) (№84) | ACC, CEO |
| POST | `/payroll-withholdings/{id}/approve` **$ ⚑** | утверждение: Дт 2030 / Кт 1100 (`PAYROLL_WITHHOLD_ACCOUNTABLE`); `422 withholding_exceeds_limit` с `details` (`accountable_debt`, `salary_due`, `legal_limit`); `409 withholding_limit_not_configured` | **CEO** |
| POST | `/payroll-withholdings/{id}/reject` | отказ: `reason` | **CEO** |

Ведомость в ответе: `is_preliminary`, `final_approval_blockers[]`, `withheld_total`. `POST /payroll-sheets/{id}/approve` → `409 final_approval_blocked` с `details.reasons` (`period_not_finished`, `timesheets_not_accepted`, `sheet_outdated`). `POST /payroll-sheets/{id}/corrections` принимает `kind=WITHHOLDING` + `withholding_id` (только CEO).

Статусы ведомости: `DRAFT`, `SUBMITTED`, `APPROVED`, `PARTIALLY_PAID`, `PAID`. Зарплата директора в этих ответах для `ACC` отсутствует (ведётся в `director`).
Повторная выплата сверх начисленного по строке → `422 payout_exceeds_accrued`.

---

## 17. `recurring` — регулярные платежи (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/recurring-schedules` | графики | CEO *; ACC — где он ответственный |
| POST, PATCH | `/recurring-schedules[/{id}]` | черновик графика: `payee`, `expense_category_id`, `amount`, `currency`, `periodicity`, `pay_day`, `responsible_id`, `required_doc_types[]`, `approved_limit`, `valid_from`, `valid_to` | CEO |
| POST | `/recurring-schedules/{id}/approve` **⚑** | утверждение графика (единовременное) | CEO |
| POST | `/recurring-schedules/{id}/suspend` , `/resume` , `/terminate` | управление; `terminate` — досрочное прекращение, график получает статус `EXPIRED` (канон §9.7; отдельного `TERMINATED` нет), новые заявки не формируются, уже созданные остаются | CEO |
| GET | `/recurring-schedules/{id}/occurrences` | сформированные заявки | CEO; ответственный |

Заявки создаются фоновой задачей (идемпотентно: одна заявка на график и период). Заявка в пределах графика создаётся сразу
`APPROVED`; изменение суммы/условий → заявка `SUBMITTED` и требует нового утверждения. Банк-переводы система не выполняет.

---

## 18. `expenses` — категории, административный бюджет, активы (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/expense-categories` | дерево категорий (`kind`: `PROJECT`, `ADMINISTRATIVE`, `ASSET`, `PERSONAL`) | все (без `PERSONAL` для не-CEO) |
| POST, PATCH | `/expense-categories[/{id}]` | управление | CEO |
| GET | `/admin-budget?year=…` | административный бюджет: план/факт по категориям и месяцам | CEO |
| POST | `/admin-budget/versions` ; POST `/admin-budget/versions/{id}/approve` **⚑** | версии бюджета | CEO |
| GET, POST | `/fixed-assets` | долгосрочные активы (счёт 1500) | CEO; ACC — создание по утверждённой заявке |
| GET, PUT | `/admin-allocation-method` **⚑** | методика распределения административных расходов по проектам | CEO |

Реализовано (A3-05b, 13.12.2026): `GET /admin-budget?year=` (план утверждённой версии и факт — признанный расход 6010 по `fact_date`, сторно уменьшает факт; оплаты без документа не входят), `GET, POST /admin-budget/versions`, `GET, PUT /admin-budget/versions/{id}` (PUT — только черновик), `POST /admin-budget/versions/{id}/approve` (прежняя версия → `SUPERSEDED`); POST — ⚑ и `Idempotency-Key`. `GET /fixed-assets` — реестр 1500 по главной книге, только чтение; `POST /fixed-assets` не реализован: актив возникает признанием по проверенному документу заявки категории `CAPITAL_ASSET`. Для остальных ролей все маршруты — 404. Контроля лимита административного бюджета при утверждении заявки нет — `OPEN_QUESTIONS.md` № 102. `/admin-allocation-method` — не реализован (№ 14).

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
| POST | `/director/salary-accruals` **$** | начисление зарплаты директора (v0.2): Дт 6020 Кт 2030 с зачётом на 2060 — по `ACCOUNTING_RULES.md`; в общую ведомость не входит |
| POST | `/director/salary-payouts` **$** | выплата зарплаты директора |
| POST | `/director/company-expense-payments` **$** | директор оплатил расход компании личными деньгами (v0.2): Дт 1210 Кт 2060; расход признаётся отдельно по документу (канон §9.2); `payment_request_id?`, `supplier_id?`, `amount`, `currency`, `paid_at` |
| POST | `/director/repayments-to-company` **$** | директор возвращает деньги компании (v0.2): Дт деньги Кт 2060; `money_account_id`, `amount`, `currency`, `basis` |

> **Реализовано (A3-09, 13.12.2026, AGENT-03):** `GET /director/summary`, `GET /director/operations` (`date_from`, `date_to`), `POST /director/contributions`, `/director/contribution-returns` (не больше сальдо 3010), `/director/personal-expenses`, `/director/repayments-to-company`. Тело команд: `money_account_id`, `amount`, `operation_date` (необязательно), `basis` (обязательно); валюта берётся из счёта. Заголовок `Idempotency-Key` обязателен; повтор — та же проводка, тот же ключ с другим телом — 409. Для остальных ролей — 404. Пока не реализованы: займы собственника (2050), зарплата директора, оплата директором расходов компании — требуют интеграции с `loans`, `payroll`, `requests`.

> **Дополнено (A3-09, STAGE 2 completion, AGENT-03):** `POST /director/owner-loans` (OWNER_LOAN_RECEIVE, Дт деньги / Кт 2050), `POST /director/owner-loan-repayments` (OWNER_LOAN_REPAY, Дт 2050 / Кт деньги; не больше сальдо 2050 в TJS и в валюте счёта — `exceeds_owner_loans`). Вместо `/director/owner-loans/{id}/repayments`: отдельного объекта «заём собственника» нет, погашается общее сальдо 2050. `POST /director/salary-accruals` (DIR_SALARY_ACCRUE, Дт 6020 [категория `OFFICE_SALARY`] / Кт 2030 по карточке директора; тело `amount`, `period` = YYYY-MM-01, `basis`; одно начисление за месяц: повтор с той же суммой — та же проводка, с другой — 409). `POST /director/salary-payouts` (DIR_SALARY_PAY, Дт 2030 / Кт деньги, только TJS, не больше начисленного и не выплаченного — `exceeds_salary_due`). `POST /director/salary-offsets` (DIR_SALARY_OFFSET, Дт 2030 / Кт 2060; `amount`, `basis`). `POST /director/company-expense-payments` (DIR_PAID_FOR_COMPANY, Дт 1210 [поставщик] / Кт 2060; `supplier_id`, `amount` в TJS, `basis`; `payment_request_id` пока отклоняется — вопрос №103). `GET /director/summary` дополнительно возвращает `salary_due_2030`. **STAGE 3 (AGENT-03):** `POST /director/settlements-to-director` (DIR_SETTLE_OUT, Дт 2060 / Кт деньги; тело как у `/director/repayments-to-company`; не больше кредитового сальдо 2060 в TJS и в валюте счёта — `exceeds_company_debt_to_director`; частичный и полный возврат; расход не признаётся). Все проводки конфиденциальны; команды директора одной компании сериализуются advisory-блокировкой модуля. Карточка сотрудника-директора — `payroll_employee` с `user` = CEO; без неё начисление отклоняется (`director_employee_missing`).

---

## 20. `catalog` — товары, история закупок, цены (AGENT-03)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/products?q=…` | поиск по производителю/модели/артикулу/альтернативным написаниям | CEO, ACC — карточки; REQ — только наименования без цен. **v0.2**: `ENG` в `RBAC_MATRIX.md` доступа не имеет (вопрос §26) |
| POST, PATCH | `/products[/{id}]` | карточка: `manufacturer`, `full_name`, `model` (точная), `sku`, `specs`, `unit`, `category`, `aliases[]` | CEO, ACC |
| POST | `/products/merge-proposals` ; POST `/…/{id}/approve` | объединение дублей — **только вручную**, утверждает CEO; автоматического слияния моделей нет | ACC предлагает / CEO утверждает |
| GET | `/products/{id}/purchases` | история закупок (поставщик, дата, количество, цена, валюта, курс, проект) | CEO; ACC — только свои закупки |
| GET | `/products/{id}/price-stats` | последняя, мин., макс., средневзвешенная цена; поставщики | CEO |
| POST | `/price-analysis/compare` | сравнение позиции/заявки с историей: отклонение в % и деньгах, признаки несопоставимости (налоги, доставка, курс, партия, условия оплаты) | **CEO** (v0.2: по `RBAC_MATRIX.md` анализ цен — только директор; вопрос §26) |

Ответ сравнения содержит `comparable: true|false` и `caveats[]`; формулировка «переплата» в API не используется — только `deviation`.

---

## 21. `reports` — отчёты, календарь, экспорт (AGENT-04 рендер; данные — сервисы владельцев)

Подробные спецификации — `docs/REPORTS_SPEC.md`.

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| — | ~~`/dashboard/ceo`~~ | **не реализовано (сверка 14.12.2026).** Панель директора P-010 собирается из `GET /treasury/summary`, `/payment-requests`, `/transfers`, `/receivables`, `/cash-reconciliations`, `/adjustments`, `/accountable/balances`; для блоков P&L, платёжного календаря и AI-аудита API нет — нужна задача владельца модуля | CEO |
| — | ~~`/dashboard/cashier`~~, ~~`/dashboard/accountant`~~, ~~`/dashboard/engineer`~~, ~~`/dashboard/requester`~~ | **не реализовано.** Панели P-011…P-014 вызывают существующие маршруты списков (см. `UI_PAGE_MAP.md`, столбец API); сводного маршрута нет | соответствующая роль |
| GET | `/reports` | каталог отчётов, доступных роли | все |
| GET | `/reports/{report_code}?period=…&…` | данные отчёта (JSON) | по матрице `REPORTS_SPEC.md` |
| POST | `/reports/{report_code}/exports` | заказать экспорт: `format` (`PDF`, `XLSX`), параметры → `202` + `export_id`; журналируется | по матрице |
| GET | `/exports/{id}` | статус: `PENDING`, `READY`, `FAILED`, `EXPIRED` | автор |
| GET | `/exports/{id}/download-url` | одноразовая ссылка (≤ 60 с), файл хранится ≤ 24 ч | автор |
| GET | `/payment-calendar?horizon=7|15|30` или `date_from/date_to`, `currency` | платёжный календарь | CEO |
| GET | `/payment-calendar/assigned` | **v0.2**: список назначенных бухгалтеру платежей по срокам — без остатков, поступлений и прогноза (по `RBAC_MATRIX.md`: «свои назначенные платежи») | ACC |
| GET | `/search?q=…` | глобальный поиск по доступным объектам | все (с фильтрацией прав) |

`report_code`: `cash-flow`, `pnl`, `balance-sheet`, `cash-accounts`, `bank-operations`, `projects`, `budgets`, `accountable`,
`customers`, `suppliers`, `payroll`, `admin-expenses`, `purchase-prices`, `fx-operations`, `adjustments`, `ai-audit`;
**v0.2**: дополнительный отчёт `expense-recognition` («Расходы: признано и оплачено», `REPORTS_SPEC.md` §2.17). Параметр `include_historical=true|false` — включать ли исторические данные 2026.

Параметр периода: `period=day|week|month|quarter|year|custom` + `date` либо `date_from`/`date_to`.
Экспорт формируется **теми же сервисами и с теми же правами**, что и экранная версия; обойти права через экспорт нельзя.

Показатель панели:

```json
{ "code": "free_funds", "value": "20000.00", "currency": "TJS", "as_of": "2027-01-15T05:00:00Z",
  "delta": { "value": "-5000.00", "period": "day" },
  "drilldown": "/api/v1/reservations/summary" }
```

---

### 21.1. Реализовано в коде (STAGE 1, начало T2) — `backend/apps/reports`

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/reports` | каталог отчётов роли: `code`, `title`, `confidential`, `uses_period`, `export_formats` | все (у `CHIEF_ENGINEER` и `REQUESTER` список пуст) |
| GET | `/reports/{code}?date_from=&date_to=&currency=` | отчёт единой формы: `columns`, `rows` (`key`, `label`, `kind` = `SECTION`/`LINE`/`TOTAL`/`MEMO`, `cells`, `drill`), `control` (`reconciled`, `checks`), `notes`; суммы — строками | по матрице, иначе `404` |
| GET | `/reports/{code}/drilldown?line={key}&…` | операции строки (`drill = true`); чужая и несуществующая строка — одинаковый `404` | по матрице |
| POST | `/reports/{code}/exports` ⚑ (для грифа «К») | тело `{format: "XLSX" | "PDF", params: {…}}` → файл `.xlsx` или `.pdf` в ответе (PDF строится из того же словаря отчёта, внешние ресурсы при рендере не загружаются); пишется `reports.exported` в аудит (формат, параметры, число строк, SHA-256) | по матрице |

Готовые коды: `cash-flow`, `pnl`, `balance-sheet` (только CEO), `cash-accounts` (CEO; кассир — свои кассы), `accountable`
(CEO; бухгалтер — свой подотчёт; кассир — выданное им и возвращённое ему), `expense-recognition` (CEO; бухгалтер — свои и назначенные заявки).
Отличия от целевого контракта выше (временные): экспорт синхронный (без `202`/`export_id`, очередь Celery — позже); `PDF` отвечает
`400 format_not_supported` (WeasyPrint не установлен); период задаётся только `date_from`/`date_to` (по умолчанию — текущий месяц, дни Душанбе);
несверенный отчёт (`control.reconciled = false`) экспорт не отдаёт: `409 report_not_reconciled`. Открытие отчёта с грифом «К» пишет `reports.viewed`.
Экспорт не директором создаёт директору уведомление `REPORT_EXPORTED`.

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

### 22.1. Реализовано в коде (STAGE 1) — `backend/apps/notifications`

`GET /notifications?unread=true&limit=&offset=`, `GET /notifications/unread-count` → `{unread}`, `POST /notifications/{id}/read`,
`POST /notifications/read-all` → `{marked}`. Пользователь видит только свои уведомления (приложение + RLS по получателю, в том числе для CEO);
чужое уведомление = несуществующее (`404`). Строка: `id`, `kind`, `severity`, `params` (номер объекта, без сумм и остатков), `object_type`,
`object_id`, `created_at`, `read_at`. Коды `kind`: `REQUEST_SUBMITTED`, `REQUEST_ADDITIONAL_REQUESTED`, `REQUEST_OVER_LIMIT`, `REQUEST_APPROVED`,
`REQUEST_RETURNED`, `REQUEST_REJECTED`, `BUDGET_EXCEEDED`, `BUDGET_WARNING`, `DOCUMENTS_TO_VERIFY`, `DOCUMENTS_MISSING`, `CASH_DISCREPANCY`,
`TRANSFER_DISCREPANCY`, `ADJUSTMENT_REQUESTED`, `ADJUSTMENT_DECIDED`, `SECURITY_ACCESS_DENIED`, `REPORT_EXPORTED`.
Не реализовано: `preferences`, привязка Telegram (есть только выключенный каркас провайдера без сети), `stream`.

## 23. `ai` — AI Gateway, аудит, чат, отчёты (AGENT-05)

| Метод | Путь | Назначение | Роли |
|---|---|---|---|
| GET | `/ai/status` | доступность провайдера, включён ли внешний AI, расход бюджета | CEO |
| GET, PATCH | `/ai/settings` **⚑** | провайдер, включение/отключение внешнего AI, лимит расходов, маскирование | CEO |
| GET | `/ai/findings` | находки AI-01…AI-06: `agent`, `severity`, `object`, `evidence[]`, `confidence`, `status`, `is_confidential` | CEO *; ACC — по своим заявкам/документам (только AI-01, AI-05, только `is_confidential: false`); REQ — замечания по своим заявкам |
| POST | `/ai/findings/{id}/acknowledge` , `/dismiss` , `/escalate` | обработка находки человеком | **CEO** (v0.2: в `RBAC_MATRIX.md` у бухгалтера только чтение результатов по своим заявкам; вопрос §26) |
| POST | `/ai/checks` | запросить проверку объекта (`object_type`, `object_id`) → `202` | **CEO** (v0.2: проверка документов запускается автоматически при загрузке; ручной запуск бухгалтером — вопрос §26) |
| GET | `/ai/checks/{id}` | **v0.2**: `run_status` — состояние запуска (`QUEUED`, `RUNNING`, `COMPLETED`); `result` — итог по канону §6a (`PASSED`, `FAILED`, `WARNING`, `MANUAL_REVIEW_REQUIRED`, `ERROR`), заполняется при `COMPLETED` | CEO; ACC — по своим заявкам |
| GET, POST | `/ai/chat/sessions` | сессии персонального чата | **CEO** |
| POST | `/ai/chat/sessions/{id}/messages` | вопрос → ответ (SSE-стрим); в ответе `sources[]` — ссылки на отчёты/операции платформы | **CEO** |
| GET | `/ai/daily-reports` ; `/ai/daily-reports/{date}` | ежедневные отчёты 10:00; также `weekly`, `monthly` | **CEO** |
| GET | `/ai/request-log` | журнал AI-запросов и расходов | CEO |

Контрактные гарантии: у AI нет эндпоинтов записи в финансовые модули; при недоступности AI проверки получают
`result: MANUAL_REVIEW_REQUIRED` (отказ AI никогда не даёт `PASSED`), ответ `503 external_service_unavailable` затрагивает только раздел `/ai`.
Каждый числовой показатель в ответе чата получен детерминированным инструментом и снабжён `source`.
**v0.2**: `/ai/chat/*` для не-CEO — `404`; данные счетов 1005 и 1010 доступны инструментам только в контексте `CEO`; исторические неподтверждённые операции в ответах помечаются `historical_unconfirmed` и не выдаются за проверенные.

---

## 24. `importer` — мастер импорта и исторический учёт 2026 (AGENT-05) — v0.2

### 24.1. Пакеты импорта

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
**v0.2** (канон §9.3). Операции 2026 проводятся в главной книге: `is_historical: true`, финансовый год 2026, `doc_confirmation`
(`CONFIRMED` — есть подтверждающий документ; `UNCONFIRMED` — нет, «аудит не пройден»). Прежний признак `is_unverified_history` из контракта исключён.
`data_kind` дополнен: `OPENING_2026` (остатки на 01.01.2026 через 3090), `OPENING_PROVISIONAL` (временные остатки на 31.12.2026).
`GET …/preview` возвращает влияние пакета на остатки по счетам и на расчётные остатки на 31.12.2026.

### 24.2. Источник остатков на 01.01.2027 и сверка (только `CEO`)

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/history/summary` | загружено по видам данных и месяцам, доля `CONFIRMED`, пакеты, статус сверки |
| GET | `/history/opening-source` | текущий источник остатков: `PROVISIONAL` (временная проводка) или `HISTORICAL` (историческая цепочка) — **активен ровно один** |
| GET | `/history/provisional-balances` | временные начальные остатки по счетам (включая 1005) |
| GET | `/history/reconciliation?date=2026-12-31` | расчётные остатки против фактических: кассы, 1005, банк, подотчёт, дебиторка, кредиторка; расхождения |
| PUT | `/history/reconciliation/actuals` | ввод фактических остатков на 31.12.2026 |
| POST | `/history/reconciliation/approve` **$ ⚑** | утвердить сверку: проводка `HISTORY_RECONCILIATION` (корреспонденция 3090) на сумму расхождений |
| POST | `/history/switch-opening-source` **$ ⚑** | одной транзакцией: утверждение исторического пакета + сторно `OPENING_PROVISIONAL`; тело содержит ожидаемые остатки для контроля; при несовпадении → `422 opening_source_conflict`, ничего не меняется |

Инвариант контракта: не существует состояния, в котором активны оба источника или ни одного (после первого ввода остатков).
Бухгалтер и кассир видят только строки своих пакетов; исторические проводки, остатки и сверку — только `CEO` (OL-11).
Перед `switch-opening-source` сервер требует свежую резервную копию (`BACKUP_RESTORE_GUIDE.md` §8a) → иначе `409 backup_required`.

---

## 25. Сквозные гарантии контракта (проверяются тестами AGENT-05)

1. Ни один эндпоинт не принимает `company_id` от клиента; данные другой компании → `404`.
2. `CEO_ON_HAND`, `HOME_CASH`, `director`, `receivables`, `loans`, `/treasury/summary`, `/dashboard/ceo` (не реализован), `/ai/chat`, `/history/*` — только `CEO`.
3. Ни один ответ для `ACC`/`CSH`/`ENG`/`REQ` не содержит общих балансов, прибыли и поступлений от заказчиков — ни в полях, ни в агрегатах, ни в `warnings`, ни в текстах ошибок.
4. Для проведённых операций нет `PUT`/`PATCH`/`DELETE`.
5. Все эндпоинты с **$** отклоняют запрос без `Idempotency-Key` и безопасно переживают повтор.
6. Экспорт, поиск, уведомления и AI используют те же проверки прав, что и основной API.
7. **v0.2.** Оплата без подтверждающего документа не увеличивает ни один расходный счёт; `expense_recognized = paid − paid_without_documents + recognized_unpaid` для каждой заявки.
8. **v0.2.** Активен ровно один источник остатков на 01.01.2027.
9. **v0.2.** `ACC` не может закрыть заявку выше `accountant_self_close_limit`; при лимите `0.00` — ни одну.

## 26. Открытые вопросы к контракту (v0.2)

Спорные места прав: контракт приведён к `RBAC_MATRIX.md` (более строгий вариант); ослабление — только решением директора.

| № | Вопрос | Сейчас в контракте | Последствие иного решения |
|---|---|---|---|
| 1 | Может ли бухгалтер вводить ручной курс валюты? | только CEO | если да — бухгалтер влияет на TJS-эквивалент собственных операций; нужен контроль отклонения от курса НБТ |
| 2 | Может ли бухгалтер изменять карточку поставщика? | только создание | если да — возможна подмена реквизитов получателя; нужна история изменений и уведомление CEO |
| 3 | Может ли бухгалтер проверять документы по оплатам, которые сам провёл? | да, запрета нет; закрытие ограничено лимитом | если запретить — нужен второй проверяющий (кроме CEO его нет), все такие заявки проверяет директор |
| 4 | Показывать ли бухгалтеру значение лимита самостоятельного закрытия? | нет, только признак «могу закрыть» | если да — проще работать, но лимит становится известен и допускает дробление заявок под лимит |
| 5 | Нужен ли бухгалтеру вид платёжного календаря? | да, только список назначенных ему платежей без остатков | если нет — сроки он видит лишь в списке заявок |
| 6 | Нужен ли главному инженеру справочник товаров при создании заявок? | нет доступа | если да — только наименования без цен, как у заявителя |
| 7 | Может ли бухгалтер сравнивать цены по своим заявкам? | нет, анализ цен — только CEO | если да — бухгалтер видит историю цен, в том числе по чужим закупкам; потребуется фильтр |
| 8 | Может ли бухгалтер обрабатывать находки AI и запускать проверки вручную? | нет, только чтение по своим заявкам | если да — бухгалтер может отклонить находку по собственной операции |
| 9 | Видят ли кассир и бухгалтер историю изменений объекта и статус периода? | история — через ленту заявки; период — признаком «открыт / закрыт» | — |

Вопросы к владельцам модулей (не к директору):
- Маршруты `/history/*`, `/expense-recognition/summary`, `/payment-calendar/assigned`, `/transfers/instant`, `/settings/history` — предложение AGENT-04; утверждают AGENT-02, AGENT-05, AGENT-01.
- Значения `close_mode` — по `DATABASE_SCHEMA.md` §7a; поле способа оплаты труда — `pay_scheme` в схеме и в контракте (канон §9.7, исправлено).
- Список команд со step-up 2FA (**⚑**) сверить с `SECURITY_POLICY.md` §2a.
- Состав `committed_total` бюджета — только по `FINANCIAL_MODEL.md` п. 7.3 (канон §9.7).

## 27. Сводка изменений v0.2

| Раздел | Изменение |
|---|---|
| §1.2 | источники курса: `NBT`, `MANUAL`, `ACTUAL_DEAL`, `CARRYING` |
| §1.7, §1.8 | новые коды ошибок и предупреждений |
| §3 | настройка `accountant_self_close_limit`, история настроек; ручной курс — только CEO |
| §6 | фильтры и поля исторических проводок; статус периода и история объекта — только CEO |
| §7.1 | `kind` вместо `type`, полный перечень включая `CEO_ON_HAND`, `TRANSIT`, `ACCOUNTABLE`; резерв — по валюте, не по счёту |
| §7.2 | стороны передачи — денежные счета; направления с 1005; `/transfers/instant` |
| §8.1–8.4 | показатели признания расхода; команда `recognize-expense`; закрытие с лимитом бухгалтера |
| §9 | подотчёт — счёт вида `ACCOUNTABLE` |
| §11 | поля этапа, статусы, состав бюджета, `ADMINISTRATIVE`; проекты и бюджеты в T1 |
| §12, §20, §21, §23 | права приведены к `RBAC_MATRIX.md` |
| §13, §14 | поступление на 1005; накладная как признание расхода; авансы без документов |
| §23 | статус запуска и результат проверки AI раздельно |
| §24 | исторический учёт 2026, источник остатков, сверка на 31.12.2026 |
- Круг исправлений по находкам перекрёстной проверки (канон §9.7): `POST /work-acceptances` в `receivables` с автозачётом аванса и ручным зачётом для исключений; `receipt.kind` = `ADVANCE`, `PARTIAL`, `STAGE`, `FINAL`, `REFUND`; договор — `PATCH` до первой операции, далее `amendments`; команды смены статуса проекта; `warn_threshold_pct`, `status` версии и `limit_state` бюджета; три команды `director`; `pay_scheme`; `terminate` → `EXPIRED`.

## 28. Сводка изменений v0.3 (решения директора от 11.12.2026, `CLAUDE.md` §10)

| Раздел | Изменение | Основание |
|---|---|---|
| §2 | Раздел сверен с кодом `identity`: добавлен `GET /auth/csrf`, фактические ответы `login` и `me`; 2FA, сессии, пользователи — контракт «уточнить по коду AGENT-01» | код фундамента |
| §6 | `entry_date` и `fact_date` в проводке; исключение из `409 period_closed` для признания расхода | №27, №37, находки S-01, S-02 |
| §7.5 | резерв только по фонду валюты, без счёта; сигнал достаточности без сумм | №6 |
| §8 | владелец — AGENT-03; `LABOR`; агрегаты `documents_pending_verification`, `paid_without_verified_documents`, `refunded`; `approve` — только валюта фонда; проверка и отклонение **на уровне документа**; команда `recognize-expense` исключена; бухгалтер не проверяет документы по собственным оплатам; лимит 0 → `can_self_close: false` | №2, №6, №7, №8, №27, №37, `API_ROUTE_CONFIRMATION_A03.md` |
| §9 | владелец — AGENT-03 | §10.1 |

## 29. Сводка изменений v0.4 (сверка с кодом, ночная сессия 11–12.12.2026)

| Раздел | Изменение | Основание |
|---|---|---|
| §1.3 | step-up только через `POST /auth/2fa/step-up`; заголовок `X-OTP-Code` исключён | код `identity/permissions.py` |
| §2 | раздел переписан по фактическому коду: вход, временный пароль, привязка и проверка 2FA, резервные коды, step-up, сессии, пользователи; сняты все пометки «уточнить»; таблица расхождений §2.4 | код `identity/api`, прогон `e2e-real` |
| §11, §12 | фактические маршруты `projects` и `counterparties` (AGENT-03) использованы клиентом как есть: списки отвечают `{"results": [...]}` без курсора; изменяющие `POST` требуют `Idempotency-Key` (`400 idempotency_key_required`); закрытое для роли — `404` | код `projects/api`, `counterparties/api` |

## 30. Сводка изменений v0.5 (экраны денег на настоящем API `treasury`)

| Раздел | Изменение | Основание |
|---|---|---|
| §7.6 | новый раздел: фактические маршруты `treasury`, 11 расхождений с контрактом §7.1–7.5 | код `treasury/api`, прогон `e2e-real` (27 шагов) |

## 31. Сводка изменений v0.6 (экраны заявок, подотчёта, поступлений на настоящем API)

Сверено AGENT-04 с кодом `requests`, `accountable`, `receivables`, `documents` при подключении экранов; проверено сценарием `frontend/scripts/e2e-real.sh` (35 шагов).

| № | Наблюдение | Как учтено в клиенте | Кому |
|---|---|---|---|
| 1 | Признак временного пароля в `/auth/me`, ответе входа и `/users*` называется `requires_credential_change` | читается в одном месте — `frontend/src/lib/api/me.ts` | — |
| 2 | Документ заявки: файл загружается в `POST /documents/files`, затем `POST /payment-requests/{id}/documents` получает `file_ids` (контрольную сумму считает сервер); без файла — 422; ответ содержит `files[]` | единственная точка — `frontend/src/lib/api/upload.ts` (`registerRequestDocument`); файл в форме обязателен; скачивание — `/documents/files/{file_id}/content` | — |
| 3 | Оплата по заявке без поставщика требует `recipient_supplier_id` | форма оплаты показывает выбор получателя, когда в заявке поставщика нет | — |
| 4 | Списки отдают `{results}` не более 200 строк, без курсора | показывается то, что пришло; постраничной подгрузки нет | AGENT-03 |
| 5 | История заявки содержит только `actor_id`; имена сотрудников в подотчёте доступны только CEO | имена не показываются там, где сервер их не отдаёт | AGENT-03 |
| 6 | Статья бюджета заявителю, инженеру и кассиру в форме не предлагается: сервер берёт её из категории расхода | названия статей бюджета есть только в словарях CEO и бухгалтера | — |
| 7 | `POST /customer-refunds` есть, экрана нет; этап в поступлении и приёмке не выбирается | отложено | AGENT-04 |
| 8 | CEO-only маршруты отвечают остальным ролям 404 | сценарий проверяет 404 для `/customer-receipts` | — |
| 9 | Выдача под отчёт кассиром из своей кассы создаётся сразу в статусе `SENT` (отдельной команды `send` не требуется) | кнопка «Передать деньги» показывается только для `CREATED` | — |
| 10 | Оплата по заявке без поставщика и без получателя: `422 supplier_required` | сообщение сервера показывается в форме | — |
| 11 | Корректировки: `POST /adjustments` (`target_type`: `journal_entry`, `cash_reconciliation`, `transfer`), `POST /cash-reconciliations/{id}/request-adjustment`; для расхождения передачи `corrected_data.resolution` = `RETURN` или `LOSS` | экраны P-058/P-059, запрос из истории сверок и из карточки передачи | исправление оплаты/расхода по заявке через `/adjustments` — AGENT-03, в работе |
| 12 | Периоды: `GET /periods/close-check?type&start`, `POST /periods/close`, `POST /periods/{id}/reopen`; источник остатков — `GET /history/opening-source` | экран P-140 | — |
| 13 | `PATCH /settings/company` принимает только изменённые поля; суммы строкой; пустой лимит обмена — `null` | экран P-182 | — |
| 14 | `/treasury/summary` отдаёт `balance_on_accounts`, `in_transit`, `balance_with_transit`; `balance_total` сохранён и равен `balance_on_accounts` | сводка показывает обе величины раздельно | — |
| 15 | `GET /fx-rates` доступен ролям с денежными разделами, `POST` — только CEO (остальным 404); свежий второй фактор не запрашивается | экран P-032 | AGENT-02: нужен ли step-up — на решение |
| 16 | Печатная форма `GET /payment-requests/{id}/print` — HTML с собственной политикой содержимого | ссылка из карточки заявки; прокси frontend передаёт заголовок `Content-Security-Policy` | страница P-045 остаётся заглушкой |
| 17 | Не подключены на клиенте: `reopen`, `request-additional-approval`, `decline-additional`, `submit-for-verification`, фильтры `awaiting=` и `overdue=true`, `/history/summary`, `/history/provisional-balances`, `/history/reconciliation`, `/fx-revaluations`, `/fx-rates/sync` | отложено | AGENT-04 |
| 18 | `/cash-reconciliations` для бухгалтера — 404 | сценарий принимает 404; экран сверки бухгалтеру и раньше не существовал | — |
