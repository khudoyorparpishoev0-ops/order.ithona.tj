# DATABASE_SCHEMA — IT-HONA FINANCE

Версия 0.2 (STAGE 0.1, на утверждение; изменения относительно 0.1 помечены «v0.2», сводка — раздел 7a). Владелец: AGENT-01; таблицы модулей уточняют их владельцы (`CLAUDE.md`, раздел 3). PostgreSQL 16.

## 1. Общие соглашения

- Имена таблиц: `<module>_<entity>` в единственном числе (например, `ledger_journal_entry`). Ниже в диаграммах префикс модуля опущен для читаемости.
- **v0.2 (канон §9.7).** Первичный ключ всех бизнес-таблиц: `id UUID` (UUID v7, генерируется приложением, упорядочен по времени); в API передаётся строкой. `bigint` для идентификаторов не используется. Отдельного `public_id` нет. Счётчики (`audit_log.seq`, `journal_entry.number`, `money_account_balance.version`) остаются `BIGINT`.
- Каждая бизнес-таблица: `company_id UUID NOT NULL REFERENCES core_company`, `created_at TIMESTAMPTZ`, `created_by_id`, `updated_at`. Исключения: `core_company`, `core_currency`.
- Деньги `NUMERIC(20,2)`, курсы `NUMERIC(20,8)`, количество `NUMERIC(20,4)`. Валюта — `CHAR(3)` FK на `core_currency`.
- Время — `TIMESTAMPTZ` (UTC). Учётная дата операции — `DATE` в `Asia/Dushanbe` (`entry_date`).
- Статусы — `VARCHAR` + `CHECK` со значениями из `CLAUDE.md`, раздел 6.
- Внешние ключи: `ON DELETE RESTRICT` везде. Каскадного удаления финансовых данных нет.
- Уникальности всегда включают `company_id`.
- Физического удаления нет для: проводок, оплат, передач, документов, аудита. Справочники — `is_active`.

## 2. ER-диаграммы

### 2.1. Основа, пользователи, аудит

```mermaid
erDiagram
  company ||--o{ membership : has
  user ||--o{ membership : has
  user ||--o{ totp_device : owns
  user ||--o{ recovery_code : owns
  user ||--o{ session : opens
  user ||--o{ login_event : produces
  company ||--o{ company_setting : has
  currency ||--o{ fx_rate : quoted
  company ||--o{ numerator : has
  company ||--o{ audit_log : has
  company ||--o{ employee : employs
  user |o--o| employee : "linked to"

  company { uuid id PK  text name  char3 base_currency  text timezone }
  user { uuid id PK  text email UK  text password_hash  bool is_active  timestamptz password_changed_at }
  membership { uuid id PK  uuid company_id FK  uuid user_id FK  text role  bool is_active }
  fx_rate { uuid id PK  uuid company_id FK  char3 currency  date rate_date  numeric rate  text source }
  audit_log { uuid id PK  uuid company_id FK  bigint seq  uuid actor_id  text action  text object_type  uuid object_id  jsonb payload  bytea prev_hash  bytea hash }
```

### 2.2. Финансовое ядро и казначейство

```mermaid
erDiagram
  ledger_account ||--o{ entry_line : "posted to"
  journal_entry ||--|{ entry_line : contains
  journal_entry |o--o| journal_entry : "reversed by"
  fiscal_period ||--o{ journal_entry : covers
  money_account ||--o{ entry_line : analytic
  money_account ||--|| money_account_balance : has
  money_account ||--o{ transfer : "from / to"
  money_account ||--o{ cash_reconciliation : reconciled
  money_account ||--o{ fx_exchange : "from / to"
  transfer ||--o{ journal_entry : posts
  fx_exchange ||--|| journal_entry : posts
  idempotency_record }o--|| user : by
  company ||--|| opening_source : has

  ledger_account { uuid id PK  uuid company_id FK  text code  text name  text type  bool is_confidential }
  journal_entry { uuid id PK  uuid company_id FK  bigint number  date entry_date  text operation_type  text status  text idempotency_key  text source_type  uuid source_id  uuid reversal_of_id FK  uuid reversed_by_id FK  bool is_confidential  bool is_historical  text doc_confirmation  int fiscal_year  text description  uuid adjustment_id  uuid import_batch_id  uuid posted_by_id  uuid approved_by_id  timestamptz posted_at }
  entry_line { uuid id PK  uuid company_id FK  uuid entry_id FK  uuid account_id FK  text side  char3 currency  numeric amount  numeric fx_rate  text fx_rate_source  date fx_rate_date  numeric amount_base  bool is_confidential  uuid money_account_id  uuid employee_id  uuid counterparty_id  uuid project_id  text budget_item  uuid expense_category_id  uuid payment_request_id  uuid loan_id }
  money_account { uuid id PK  uuid company_id FK  text name  text kind  char3 currency  uuid ledger_account_id FK  uuid responsible_user_id  uuid employee_id  numeric opening_balance  date last_reconciled_on  bool is_confidential  bool is_active }
  money_account_balance { uuid money_account_id PK  numeric balance  bigint version }
  transfer { uuid id PK  uuid company_id FK  uuid from_account_id FK  uuid to_account_id FK  numeric amount  char3 currency  text status  uuid sender_id  uuid receiver_id  numeric received_amount  timestamptz sent_at  timestamptz received_at  text purpose }
  reservation { uuid id PK  uuid company_id FK  uuid payment_request_id FK  uuid intended_money_account_id  char3 currency  numeric amount  numeric released_amount  text status  text funding_mode }
  cash_reconciliation { uuid id PK  uuid company_id FK  uuid money_account_id FK  date day  numeric opening  numeric calculated  numeric actual  numeric difference  text status  text explanation }
  fx_exchange { uuid id PK  uuid company_id FK  uuid from_account_id FK  uuid to_account_id FK  numeric from_amount  numeric to_amount  numeric actual_rate  numeric fee  uuid performed_by_id }
  opening_source { uuid company_id PK  text mode  timestamptz switched_at  uuid switched_by_id  uuid history_batch_id }
  fiscal_period { uuid id PK  uuid company_id FK  text type  date start_date  date end_date  text status  uuid closed_by_id  text reopen_reason }
```

### 2.3. Заявки, документы, подотчёт, корректировки

```mermaid
erDiagram
  payment_request ||--|{ request_item : has
  payment_request ||--o{ approval_event : history
  payment_request ||--o{ request_payment : paid
  payment_request ||--o{ request_refund : refunded
  payment_request ||--o{ reservation : reserves
  payment_request ||--o{ document_allocation : confirmed
  document ||--o{ document_allocation : "split into"
  document ||--|{ stored_file : files
  document ||--o{ ai_check : checked
  employee ||--o{ accountable_issue : receives
  accountable_issue ||--o{ request_payment : funds
  accountable_issue ||--o{ accountable_return : returns
  expense_category ||--o{ required_document_rule : requires
  adjustment_request ||--o| journal_entry : "posts reversal"
  document_allocation ||--o| expense_recognition : recognizes
  expense_recognition ||--o{ supplier_offset : "offset by"
  request_payment ||--o{ supplier_offset : offsets

  payment_request { uuid id PK  uuid company_id FK  text number UK  date request_date  uuid initiator_id  uuid responsible_id  uuid project_id  uuid expense_category_id  text budget_item  uuid supplier_id  char3 currency  numeric requested_amount  numeric approved_amount  date due_date  text priority  text approval_status  text payment_status  text document_status  bool is_closed  uuid recurring_schedule_id }
  request_item { uuid id PK  uuid request_id FK  uuid product_id  text name  text manufacturer  text model  numeric quantity  text unit  numeric price  numeric total }
  request_payment { uuid id PK  uuid company_id FK  uuid request_id FK  uuid journal_entry_id FK  text source_kind  uuid money_account_id  uuid accountable_issue_id  uuid supplier_id  numeric amount  char3 currency  date paid_on  text payment_method  bool over_limit  bool performed_outside_platform  text violation_reason  uuid paid_by_id }
  expense_recognition { uuid id PK  uuid company_id FK  uuid request_id FK  uuid document_allocation_id FK  uuid supplier_id  date fact_date  date recognized_on  uuid verified_by_id  timestamptz verified_at  numeric amount  char3 currency  numeric amount_base  text account_code  uuid project_id  text budget_item  uuid expense_category_id  uuid journal_entry_id FK }
  supplier_offset { uuid id PK  uuid company_id FK  uuid request_payment_id FK  uuid expense_recognition_id FK  numeric amount  uuid journal_entry_id FK }
  document { uuid id PK  uuid company_id FK  text doc_type  text number  date doc_date  date received_on  bool confirms_receipt  uuid supplier_id  char3 currency  numeric total_amount  text content_hash  text verification_status  uuid uploaded_by_id  bool is_confidential }
  stored_file { uuid id PK  uuid company_id FK  uuid document_id FK  text bucket  text object_key  text sha256  bigint size  text mime  text av_status }
  document_allocation { uuid id PK  uuid company_id FK  uuid document_id FK  uuid request_id FK  numeric amount }
  accountable_issue { uuid id PK  uuid company_id FK  uuid employee_id FK  uuid money_account_id FK  uuid journal_entry_id FK  numeric amount  char3 currency  date issued_on  date docs_due_on  text purpose }
  adjustment_request { uuid id PK  uuid company_id FK  uuid target_entry_id FK  text reason  jsonb original_data  jsonb corrected_data  text status  uuid requested_by_id  uuid approved_by_id  uuid posted_entry_id FK }
```

### 2.4. Бизнес-финансы (v0.2: разбито на три диаграммы для читаемости)

#### 2.4a. Проекты, договоры, бюджеты, поступления

```mermaid
erDiagram
  counterparty ||--o{ project : "customer of"
  project ||--o{ contract : has
  contract ||--o{ contract_stage : stages
  project ||--o{ budget : has
  budget ||--|{ budget_line : lines
  project ||--o{ funding_allocation : "source / target"
  counterparty ||--o{ customer_receipt : pays
  contract ||--o{ work_acceptance : accepted
  contract_stage |o--o{ work_acceptance : "optional stage"
  customer_receipt ||--o{ advance_offset : offsets
  counterparty { uuid id PK  uuid company_id FK  text kind  text name  text contacts  char3 default_currency  int payment_term_days  bool is_active }
  project { uuid id PK  uuid company_id FK  text code UK  text name  uuid customer_id FK  text status  uuid created_by_id }
  contract { uuid id PK  uuid company_id FK  uuid project_id FK  text number  date signed_on  numeric amount  char3 currency  jsonb payment_terms }
  contract_stage { uuid id PK  uuid contract_id FK  text name  text stage_type  numeric amount  date planned_date  text due_condition  int due_days  date due_date  text status }
  budget { uuid id PK  uuid company_id FK  uuid project_id FK  int version  text status  numeric warn_threshold_pct  uuid approved_by_id }
  budget_line { uuid id PK  uuid budget_id FK  text budget_item  numeric amount  char3 currency }
  customer_receipt { uuid id PK  uuid company_id FK  uuid customer_id FK  uuid project_id  uuid contract_stage_id  uuid money_account_id  text kind  numeric amount  char3 currency  date received_on  uuid journal_entry_id FK }
  work_acceptance { uuid id PK  uuid company_id FK  uuid contract_id FK  uuid contract_stage_id  date accepted_on  numeric amount  char3 currency  uuid document_id  uuid journal_entry_id FK }
```

`customer_receipt.kind`: `ADVANCE`, `PARTIAL`, `STAGE`, `FINAL`, `REFUND` (канон §9.7). `work_acceptance` принадлежит модулю `receivables` и является единственным источником оборотов 4010; договор обязателен, этап — нет. Аванс зачитывается автоматически при приёмке (`advance_offset`).

#### 2.4b. Поставщики, каталог, займы, регулярные платежи, расходы

```mermaid
erDiagram
  counterparty ||--o{ supplier_invoice : bills
  supplier_invoice ||--|{ supplier_invoice_item : items
  product ||--o{ supplier_invoice_item : purchased
  product ||--o{ product_alias : aliases
  loan ||--o{ loan_schedule_line : schedule
  loan ||--o{ loan_operation : operations
  recurring_schedule ||--o{ payment_request : generates
  expense_category ||--o{ admin_budget_line : budgeted
  supplier_invoice { uuid id PK  uuid company_id FK  uuid supplier_id FK  uuid project_id  text number  date invoice_date  date due_date  numeric total  char3 currency  numeric paid_amount  uuid journal_entry_id FK }
  product { uuid id PK  uuid company_id FK  text manufacturer  text full_name  text model  text sku  text unit  text category  jsonb specs }
  loan { uuid id PK  uuid company_id FK  text lender  text lender_kind  numeric principal  char3 currency  numeric interest_rate  date start_date  date end_date }
  recurring_schedule { uuid id PK  uuid company_id FK  uuid payee_id  uuid expense_category_id  numeric amount  char3 currency  text periodicity  int pay_day  numeric approved_limit  date valid_from  date valid_to  uuid approved_by_id }
```

Модуль `payables` хранит накладные и строки; собственного механизма авансов и зачёта у него нет — расчёты с поставщиком идут единым механизмом `requests` (1210 / 2010 / `requests_supplier_offset`, канон §9.7).

#### 2.4c. Зарплата и личные операции директора

```mermaid
erDiagram
  employee ||--o{ rate_history : rates
  timesheet ||--|{ timesheet_line : lines
  employee ||--o{ timesheet_line : works
  payroll_sheet ||--|{ payroll_line : lines
  payroll_line ||--o{ payroll_payout : paid
  employee { uuid id PK  uuid company_id FK  text full_name  text pay_scheme  uuid user_id  bool is_active }
  rate_history { uuid id PK  uuid employee_id FK  text rate_kind  numeric rate  char3 currency  date valid_from  uuid approved_by_id }
  timesheet { uuid id PK  uuid company_id FK  date period_month  text status  uuid submitted_by_id }
  timesheet_line { uuid id PK  uuid timesheet_id FK  uuid employee_id FK  uuid project_id  date work_date  numeric days }
  payroll_sheet { uuid id PK  uuid company_id FK  date period_month  text status  uuid prepared_by_id  uuid approved_by_id }
  payroll_line { uuid id PK  uuid sheet_id FK  uuid employee_id FK  uuid project_id  numeric accrued  numeric bonus  numeric deduction  numeric advance_offset  numeric payable }
  director_operation { uuid id PK  uuid company_id FK  text kind  numeric amount  char3 currency  date op_date  uuid journal_entry_id FK }
```

### 2.5. AI, импорт, уведомления

```mermaid
erDiagram
  ai_request_log }o--|| user : by
  ai_finding }o--|| ai_check_run : from
  ai_check_run ||--o| ai_check_result : yields
  ai_chat_session ||--o{ ai_chat_message : has
  ai_report ||--o{ ai_finding : includes
  import_batch ||--|{ import_row : rows
  notification }o--|| user : recipient

  ai_request_log { uuid id PK  uuid company_id FK  text agent_code  uuid actor_id  text provider  text model  int tokens_in  int tokens_out  numeric cost_usd  text prompt_hash  text status }
  ai_finding { uuid id PK  uuid company_id FK  text agent_code  text severity  text object_type  uuid object_id  jsonb evidence  numeric confidence  text resolution }
  import_batch { uuid id PK  uuid company_id FK  text kind  text file_sha256 UK  text status  uuid uploaded_by_id  uuid confirmed_by_id }
  import_row { uuid id PK  uuid batch_id FK  int row_no  text row_hash  jsonb mapped  text dedup_status  uuid created_object_id }
  notification { uuid id PK  uuid company_id FK  uuid user_id FK  text kind  text object_type  uuid object_id  bool is_confidential  timestamptz read_at }
```

## 3. Ключевые ограничения и индексы

| Таблица | Ограничение / индекс | Назначение |
|---|---|---|
| `ledger_account` | `UNIQUE(company_id, code)` | план счетов из `CLAUDE.md` |
| `ledger_journal_entry` | `UNIQUE(company_id, fiscal_year, number)` (v0.2: нумерация внутри года, как в `FINANCIAL_MODEL.md` §2.1); `UNIQUE(company_id, idempotency_key)`; `UNIQUE(company_id, source_type, source_id, operation_type)` где применимо; индекс `(company_id, entry_date)` | нет повторного проведения |
| `ledger_journal_entry` | `UNIQUE(reversal_of_id)` | проводку можно сторнировать один раз |
| `ledger_entry_line` | `CHECK(amount >= 0 AND amount_base > 0)` (v0.2: `amount = 0` только у строк переоценки), `CHECK(side IN ('DEBIT','CREDIT'))` (v0.2: как в `FINANCIAL_MODEL.md` и API); индексы `(company_id, account_id, entry_id)`, `(money_account_id)`, `(project_id)`, `(payment_request_id)`, `(employee_id)`, `(counterparty_id)` | знак задаётся стороной, отрицательных сумм нет |
| `ledger_fiscal_period` | `UNIQUE(company_id, type, start_date)`; `EXCLUDE` на пересечение дат внутри типа | один период на дату |
| `treasury_money_account` | `UNIQUE(company_id, name)`; `CHECK(kind IN ('CEO_ON_HAND','HOME_CASH','OFFICE_CASH','BANK','TRANSIT','ACCOUNTABLE'))` (v0.2); `CHECK(kind NOT IN ('CEO_ON_HAND','HOME_CASH') OR is_confidential)`; частичный `UNIQUE(company_id, kind, currency) WHERE kind IN ('CEO_ON_HAND','TRANSIT')`; частичный `UNIQUE(company_id, employee_id, currency) WHERE kind='ACCOUNTABLE'` | |
| `treasury_money_account_balance` | `CHECK(balance >= 0)` для `CEO_ON_HAND` (v0.2), `HOME_CASH`, `OFFICE_CASH`, `TRANSIT`, `ACCOUNTABLE` (для `BANK` — настраиваемый овердрафт, по умолчанию 0) | нет необоснованного минуса |
| `treasury_transfer` | `CHECK(from_account_id <> to_account_id)`, `CHECK(amount > 0)` | |
| `treasury_reservation` | `CHECK(released_amount <= amount)`; `CHECK(status IN ('ACTIVE','RELEASED'))`, `CHECK(funding_mode IN ('FUNDED','FUTURE_FUNDING'))`; частичный `UNIQUE(payment_request_id) WHERE status='ACTIVE'` (v0.2: `money_account_id` необязателен, резерв ведётся по фонду валюты; поле справочное — «предполагаемый источник оплаты», в расчёте свободных средств не участвует и не-CEO не возвращается) | один активный резерв на заявку |
| `treasury_cash_reconciliation` | `UNIQUE(company_id, money_account_id, day)` | одна сверка в день |
| `requests_payment_request` | `UNIQUE(company_id, number)`; индексы по `initiator_id`, `responsible_id`, трём статусам | |
| `requests_request_payment` | `UNIQUE(journal_entry_id)` | одна оплата — одна проводка |
| `documents_document` | индекс `(company_id, content_hash)`; индекс `(company_id, supplier_id, number, doc_date)` | поиск дубликатов |
| `documents_document_allocation` | триггер: `SUM(amount) по document_id <= document.total_amount` | нет двойного использования расхода |
| `core_fx_rate` | `UNIQUE(company_id, currency, rate_date, source)`; запрет UPDATE/DELETE | курсы не меняются задним числом |
| `payroll_rate_history` | `EXCLUDE` на пересечение периодов одного сотрудника и вида ставки | история ставок |
| `payroll_payroll_line` | `UNIQUE NULLS NOT DISTINCT (sheet_id, employee_id, project_id)` (v0.2: строка на сотрудника и проект для разнесения 5020; `project_id IS NULL` — офис, 6020); `payroll_sheet`: `UNIQUE(company_id, period_month, kind)` | нет повторного начисления |
| `recurring` → `requests_payment_request` | частичный `UNIQUE(recurring_schedule_id, period_month)` | повтор задачи не создаёт вторую заявку |
| `importer_import_batch` | `UNIQUE(company_id, file_sha256)`; `import_row`: `UNIQUE(company_id, row_hash)` | повторный импорт |
| `identity_membership` | `UNIQUE(company_id, user_id)`; частичный `UNIQUE(company_id) WHERE role='CEO' AND is_active` | один CEO на компанию |
| `audit_audit_log` | `UNIQUE(company_id, seq)` | хеш-цепочка без пропусков |

## 4. Триггеры и защита на уровне БД

### 4.1. Баланс проводки

`CONSTRAINT TRIGGER … DEFERRABLE INITIALLY DEFERRED` на `ledger_entry_line`: при COMMIT для каждой затронутой `entry_id` проверяется

- `SUM(amount_base WHERE side='D') = SUM(amount_base WHERE side='C')`;
- строк не меньше двух;
- для одновалютной проводки дополнительно `SUM(amount)` по дебету = по кредиту.

Нарушение — исключение, транзакция откатывается целиком.

### 4.2. Неизменяемость

- `ledger_journal_entry`, `ledger_entry_line`: триггер `BEFORE UPDATE OR DELETE` → исключение. Единственное разрешённое изменение — заполнение `reversed_by_id` и `status: POSTED → REVERSED`, если `reversed_by_id` был `NULL` и новая проводка ссылается обратно через `reversal_of_id`.
- `audit_audit_log`, `identity_login_event`, `core_fx_rate`, `requests_request_payment`, `requests_approval_event`, `ai_request_log`: `BEFORE UPDATE OR DELETE` → исключение.
- У роли БД приложения отозваны `DELETE` и `TRUNCATE` на этих таблицах (`REVOKE`); триггеры — вторая линия.

### 4.3. Закрытый период

Триггер `BEFORE INSERT` на `ledger_journal_entry`: если `entry_date` попадает в `fiscal_period` со статусом `CLOSED` — исключение. Повторное открытие (`REOPENED`) — только сервисом с ролью `CEO`, с обязательной причиной и записью в аудит.

### 4.4. Конфиденциальный счёт

Триггер `BEFORE INSERT` на `ledger_entry_line`: если счёт или `money_account` помечен `is_confidential`, то `journal_entry.is_confidential` обязан быть `TRUE` (флаг выставляет `post_entry`). Проводка, затрагивающая 1005 (v0.2), 1010 или счета 2050/2060/3010, всегда конфиденциальна целиком.

## 5. Row-Level Security

### 5.1. Роли БД

| Роль БД | Кто использует | Права |
|---|---|---|
| `fin_migrator` | только миграции (CI/CD) | владелец схемы, DDL |
| `fin_app` | backend и celery | DML, **без** `BYPASSRLS`, без DELETE на неизменяемых таблицах |
| `fin_backup` | pgBackRest | репликация/чтение |
| `fin_readonly_audit` | проверка целостности | SELECT на аудит |

`ALTER TABLE … FORCE ROW LEVEL SECURITY` на всех бизнес-таблицах, чтобы политика действовала и на владельца.

### 5.2. Контекст сессии

В начале каждой транзакции middleware выполняет:

```
SET LOCAL app.company_id = '<id>';
SET LOCAL app.user_id    = '<id>';
SET LOCAL app.role       = '<CEO|CASHIER|ACCOUNTANT|CHIEF_ENGINEER|REQUESTER>';
```

Без установленного контекста политики возвращают ноль строк (безопасный отказ). Celery-задача устанавливает контекст пользователя, от имени которого работает; системные задачи — контекст `SYSTEM` с явно перечисленными политиками (только то, что нужно задаче).

### 5.3. Политики

1. **Изоляция компаний** (все бизнес-таблицы, `USING` и `WITH CHECK`):
   `company_id = current_setting('app.company_id')::uuid`.
2. **Конфиденциальные строки** (`RESTRICTIVE`-политика на `ledger_journal_entry`, `ledger_entry_line`, `treasury_money_account`, `treasury_money_account_balance`, `treasury_transfer`, `treasury_cash_reconciliation`, `documents_document`, `documents_stored_file`, `notifications_notification`):
   `NOT is_confidential OR current_setting('app.role') = 'CEO'`.
   Для `entry_line` флаг берётся из родительской проводки (денормализованная колонка `is_confidential`, заполняется триггером).
3. **Модули только для CEO** (все таблицы `director_*`, `receivables_*`, `loans_*`, `ai_chat_*`, `ai_daily_report`, `ledger_fiscal_period` на запись):
   `current_setting('app.role') = 'CEO'`.
4. **Передача с участием конфиденциального счёта**: строка `transfer`, где `from_account` — `CEO_ON_HAND` (v0.2) или `HOME_CASH`, помечается конфиденциальной; для кассира-получателя создаётся неконфиденциальная проекция `treasury_incoming_transfer` (сумма, валюта, дата, отправитель = «Генеральный директор», без указания счёта-источника).

Object-level правила «свои / назначенные» (бухгалтер, заявитель, инженер) реализуются в `policies.py` + `selectors.py` и проверяются тестами; в RLS выносятся правила 1–3 как страховка от ошибки в приложении. Полная матрица — `RBAC_MATRIX.md`.

## 6. Правила миграций

1. Миграции нумеруются внутри своего модуля; владелец модуля — единственный автор его миграций.
2. Межмодульные FK согласует ORCHESTRATOR; порядок — через `dependencies` Django, циклы запрещены.
3. RLS-политики, триггеры и `REVOKE` создаются миграциями (`RunSQL` с обратной операцией), а не вручную.
4. Каждая новая бизнес-таблица в той же миграции получает `company_id`, `ENABLE` + `FORCE ROW LEVEL SECURITY` и политику изоляции. CI-тест перебирает все таблицы и падает, если у таблицы с `company_id` нет политики.
5. Необратимые миграции (удаление колонок/таблиц, преобразование данных с потерей) — только с разрешения директора; перед применением — резервная копия.
6. Миграции данных в финансовых таблицах запрещены; исправления — только проводками.
7. CI применяет все миграции на чистую PostgreSQL 16 и проверяет `makemigrations --check`.
8. Начальные данные (план счетов, валюты TJS/USD, статьи бюджета, категории расходов, матрица обязательных документов) — идемпотентные data-миграции.

## 7a. Сводка изменений v0.2 (канон `CLAUDE.md` §6a, §9)

### 7a.1. Счёт 1005 «Деньги у генерального директора»

- `ledger_account`: код `1005`, тип актив, `is_confidential = TRUE`.
- `treasury_money_account.kind = 'CEO_ON_HAND'`: ровно один счёт на валюту в компании, всегда `is_confidential`, `responsible_user_id` = CEO.
- RLS: действует та же `RESTRICTIVE`-политика конфиденциальных строк, что и для 1010 — для ролей, кроме `CEO`, строки счёта, его остатка, проводок, передач и сверок не существуют.
- Триггер 4.4 распространён на 1005: проводка с такой строкой конфиденциальна целиком.
- Передача `CEO_ON_HAND ↔ HOME_CASH`: `CHECK`/сервис допускают создание только ролью `CEO`; проводка прямая (Дт получатель / Кт источник), без 1040; `transfer` сразу получает `RECEIVED` (`sent_at = received_at`). Передача `CEO_ON_HAND → OFFICE_CASH`/`BANK` — обычная, через 1040; кассир видит её только в проекции `treasury_incoming_transfer` (отправитель «Генеральный директор»).
- `treasury_cash_reconciliation` допускает `CEO_ON_HAND` (сверяет CEO). 1005 входит в общий денежный остаток и Cash Flow.
- `receivables_customer_receipt.money_account_id` может указывать на `CEO_ON_HAND`.

### 7a.2. Исторический учёт 2026 и временные остатки (§9.3)

| Объект | Поле / ограничение | Назначение |
|---|---|---|
| `core_company_setting` | `accounting_start_date DATE` (01.01.2027), `history_start_date DATE` (01.01.2026) | граница текущего учёта |
| `ledger_journal_entry` | `is_historical BOOL NOT NULL DEFAULT FALSE`; `CHECK(NOT is_historical OR entry_date < accounting_start_date)` (триггером, дата из настроек) | признак исторической проводки |
| `ledger_journal_entry` | `doc_confirmation VARCHAR CHECK IN ('CONFIRMED','UNCONFIRMED','NOT_APPLICABLE')` | историческая операция без документов — `UNCONFIRMED`, аудит не пройден |
| `ledger_journal_entry` | `fact_date DATE NULL` | дата факта, если документ проведён после закрытия его периода: `entry_date` — в открытом периоде, `fact_date` — фактическая дата; отчёты могут показывать обе |
| `ledger_journal_entry` | `import_batch_id` FK на `importer_import_batch` | происхождение исторических проводок |
| `ledger_journal_entry` | триггер: `operation_type='OPENING_BALANCE'` допустим только с `entry_date = history_start_date` и `is_historical`; `OPENING_PROVISIONAL` — только с `entry_date = accounting_start_date − 1` | две разные точки входа остатков |
| `ledger_opening_source` | одна строка на компанию: `mode CHECK IN ('PROVISIONAL','HISTORICAL','FINAL_NO_HISTORY')`, `switched_at`, `switched_by_id`, `history_batch_id` | единственный активный источник остатков на 01.01.2027 |

Защита инварианта «ровно один источник остатков» на уровне БД:

1. Триггер `BEFORE INSERT` на `ledger_journal_entry`: `OPENING_PROVISIONAL` разрешён, только если `opening_source.mode = 'PROVISIONAL'`.
2. Отложенный constraint-триггер на `ledger_opening_source`: при `mode = 'HISTORICAL'` в компании не должно остаться ни одной проводки `OPENING_PROVISIONAL` в статусе `POSTED` (все сторнированы), и должен существовать утверждённый исторический пакет. Проверка выполняется при COMMIT — то есть сторно временных остатков и утверждение истории возможны только одной транзакцией.
3. Обратный переход `HISTORICAL → PROVISIONAL` запрещён триггером. Допустимые переходы: `PROVISIONAL → HISTORICAL`, `PROVISIONAL → FINAL_NO_HISTORY` (только решением CEO с причиной и step-up 2FA; временные остатки становятся окончательными, исторические проводки после этого запрещены). Запись может быть создана сразу в `HISTORICAL`, если история проведена и утверждена до запуска — тогда `OPENING_PROVISIONAL` не создаётся вовсе.
4. Исторические проводки проводятся только в периоды 2026 года; после итоговой сверки (`HISTORY_RECONCILIATION`, утверждает CEO) год 2026 закрывается (`fiscal_period` `YEAR` → `CLOSED`).
5. Исторические проводки не изменяют `reservation` и не порождают уведомлений/заявок; `money_account_balance` пересчитывается в той же транзакции.

Ежедневная сверочная задача дополнительно проверяет инвариант и поднимает критическое событие при нарушении.

### 7a.3. Признание расхода по документу (§9.2)

Проект структуры (детали проводок — `ACCOUNTING_RULES.md`, владелец AGENT-02):

- `documents_document.confirms_receipt BOOL` — вычисляется из `doc_type` по матрице (накладная, акт, чек с товаром — да; договор, счёт, платёжное поручение — нет); `received_on DATE` — дата получения товара/услуги = дата признания.
- `requests_expense_recognition` — факт признания расхода: `document_allocation_id` **необязателен** (`NULL` допустим), частичный уникальный индекс `UNIQUE(document_allocation_id) WHERE document_allocation_id IS NOT NULL` (одно распределение признаётся один раз — нет двойного расхода), `UNIQUE(journal_entry_id)`; `payment_request_id` необязателен (закупка в долг без заявки — по `supplier_invoice_id`); `undocumented BOOL NOT NULL DEFAULT FALSE`, `undocumented_reason TEXT`, `approved_by_id`; `CHECK(undocumented = (document_allocation_id IS NULL AND supplier_invoice_id IS NULL))`, `CHECK(NOT undocumented OR (undocumented_reason IS NOT NULL AND approved_by_id IS NOT NULL))` — признание без документа возможно только решением CEO с причиной (ждёт решения директора). Проводка Дт расход / Кт 2010.
- `requests_supplier_offset` — зачёт Дт 2010 / Кт 1210 между оплатой и признанием в пределах одной заявки/поставщика; `CHECK(amount > 0)`; `fx_difference_base NUMERIC(20,2) NOT NULL DEFAULT 0` — курсовая разница при зачёте валютного долга (4030/6050); триггер: Σ зачётов по оплате ≤ сумма оплаты, Σ зачётов по признанию ≤ сумма признания. Это единственный механизм зачёта с поставщиком.
- `requests_request_refund` (возврат поставщика): `unexplained_refund BOOL` (возврат без понятного основания — на проверку CEO), `must_return_to_cash BOOL NOT NULL DEFAULT TRUE`, `returned_transfer_id` FK на `treasury_transfer` (факт сдачи кассиру); пока `must_return_to_cash` и нет `returned_transfer_id`, сумма не может быть источником другой оплаты (проверка в сервисе оплаты).
- `requests_request_payment` без документа проводится на 1210 (расход не признаётся); поле `over_limit` — канон §6a.
- Отчётные показатели заявки («оплачено без документов» = сальдо 1210 по заявке; «признано, но не оплачено» = сальдо 2010 по заявке) считаются из проводок по аналитике `payment_request_id`.

### 7a.4. Настройка `accountant_self_close_limit` (§9.4)

`core_company_setting`: `accountant_self_close_limit NUMERIC(20,2) NOT NULL DEFAULT 0 CHECK (>= 0)` (TJS-эквивалент; `0` — самостоятельное закрытие выключено до решения директора). RLS: `UPDATE` таблицы настроек — только `CEO`. Каждое изменение пишется в `audit` (было/стало). `requests_payment_request.closed_by_id` + `close_mode CHECK IN ('ACCOUNTANT_SELF','CEO')` фиксируют, как закрыта заявка. `can_self_close` в таблице **не хранится**: это вычисляемый признак (правило OL-10 `RBAC_MATRIX.md`: лимит > 0, наибольшее из утверждённой, оплаченной и признанной суммы ≤ лимита, нет расхождений и превышений), возвращается сервисом/API без раскрытия значения лимита бухгалтеру.

### 7a.5. Этапы договора и зарплата по проектам

- `projects_contract_stage`: `stage_type CHECK IN ('ADVANCE','MILESTONE','FINAL')`; `due_condition CHECK IN ('FIXED_DATE','AFTER_SIGNING','AFTER_ACCEPTANCE')`; `due_days INT`; `due_date DATE` (расчётная; для `AFTER_ACCEPTANCE` заполняется при приёмке). Просрочка считается только при `due_date < сегодня`.
- `payroll_payroll_line.project_id` (NULL для офиса) — аналитика 5020.

### 7a.6. Перечисления канона §6a в схеме

`fx_rate.source` и `entry_line.fx_rate_source`: `NBT`, `MANUAL`, `ACTUAL_DEAL`, `CARRYING`. `employee.pay_scheme`: `FIXED_MONTHLY`, `DAILY_RATE`, `PIECEWORK`, `COMBINED`. `timesheet.status`: `DRAFT`, `SUBMITTED`, `ACCEPTED`, `RETURNED`. `budget.status`: `DRAFT`, `APPROVED`, `SUPERSEDED`. `recurring_schedule.status`: `DRAFT`, `APPROVED`, `SUSPENDED`, `EXPIRED`. `project.status`: `PLANNED`, `ACTIVE`, `SUSPENDED`, `COMPLETED`, `CANCELLED`. `ai_check_result.status`: `PASSED`, `FAILED`, `WARNING`, `MANUAL_REVIEW_REQUIRED`, `ERROR`. `transfer.status = 'SENT'` — хранимое состояние.

### 7a.7. Таблицы, отсутствовавшие в ER v0.1 (выявлено сверкой с `API_SPECIFICATION.md` и `AI_ARCHITECTURE.md`)

| Таблица | Модуль / владелец | Назначение |
|---|---|---|
| `identity_user_grant` | identity / AGENT-01 | точечные разрешения (`requests.create` для инженера) |
| `identity_security_event` | identity / AGENT-01 | попытки несанкционированного доступа (неизменяемая) |
| `requests_assignment` | requests / AGENT-03 | явное назначение заявки/платежа бухгалтеру или кассе |
| `treasury_incoming_transfer` | treasury / AGENT-02 | неконфиденциальная проекция входящей передачи для кассира |
| `treasury_fx_revaluation` | treasury / AGENT-02 | переоценки валютных остатков |
| `receivables_work_acceptance`, `receivables_advance_offset`, `receivables_customer_refund`, `receivables_expected_receipt` | receivables / AGENT-03 | приёмка работ, зачёты, возвраты, плановые поступления |
| ~~`payables_supplier_advance`, `payables_supplier_payment_allocation`~~ | — | **исключены (канон §9.7):** дублировали механизм 1210 / 2010 / зачёт модуля `requests` |
| `payroll_salary_advance`, `payroll_payroll_payout` | payroll / AGENT-03 | авансы и выплаты |
| `expenses_fixed_asset`, `expenses_admin_budget`, `expenses_admin_allocation_method` | expenses / AGENT-03 | активы 1500, административный бюджет, методика распределения |
| `catalog_merge_proposal`, `catalog_purchase_record` | catalog / AGENT-03 | ручное объединение дублей, история закупок |
| `reports_export_job` | reports / AGENT-04 | задания экспорта (`owner_id`, срок жизни 24 ч) |
| `notifications_preference`, `notifications_telegram_link` | notifications / AGENT-04 | настройки каналов, привязка Telegram CEO |
| `ai_settings`, `ai_usage_daily`, `ai_check_run`, `ai_check_result`, `ai_extraction`, `ai_report` | ai / AGENT-05 | имена приведены к `AI_ARCHITECTURE.md` §2.1 (в v0.1 были `ai_run`, `daily_report`) |
| `importer_import_history_*` | importer / AGENT-05 | при полном проведении истории (§9.3) архивные таблицы не формируют остатков; нужны ли они — решает AGENT-05 |

`ai_finding` получает `is_confidential` (находки агентов, работающих в контексте CEO, — AI-02…AI-07 — видит только CEO).

### 7a.8. Адресные уточнения STAGE 1 (решения директора №6, №8, №37; находка S-05)

- **Резерв без связи со счётом (№6, S-05).** Из ER убрана связь `money_account ||--o{ reservation`. Резерв ведётся по фонду валюты компании: уникальность и расчёт свободных средств — по `(company_id, currency)`. Поле `intended_money_account_id` (прежнее `money_account_id`) — справочное «предполагаемый источник оплаты», **без внешнего ключа**, в расчётах не участвует и ролям, кроме CEO, не возвращается (иначе резерв раскрывал бы домашнюю кассу и счёт 1005).
- **Признание расхода после проверки документа (№37).** `requests_expense_recognition` дополнена: `fact_date DATE NOT NULL` — подтверждённая дата получения товара или услуги (№27), по ней определяется период расхода; `verified_by_id UUID NOT NULL` и `verified_at TIMESTAMPTZ NOT NULL` — кто и когда проверил подтверждающий документ; `recognized_on` — дата проведения проводки. Строка и проводка Дт расход / Кт 2010 создаются **только** в момент успешной проверки документа; непроверенный документ расхода не создаёт и показывается отдельно (статус документа). `CHECK(fact_date <= recognized_on)`; признание в закрытый период запрещено триггером периода (§4.3) — тогда применяется порядок корректировки.
- **Статья бюджета «Оплата труда» (№8).** Перечисление `budget_item` (поля `ledger_entry_line.budget_item`, `requests_payment_request.budget_item`, `projects_budget_line.budget_item`, `requests_expense_recognition.budget_item`) включает значение `LABOR`; полный список — канон `CLAUDE.md` §6a, ограничение `CHECK(budget_item IN (…,'LABOR'))` задаёт модуль-владелец таблицы.
- **Владение модулями.** Таблицы `requests_*` (включая `requests_assignment`, `requests_expense_recognition`, `requests_supplier_offset`, `requests_request_refund`) и `accountable_*` реализует и сопровождает **AGENT-03** (передано от AGENT-02 решением координатора, STAGE 1); `ledger_*` и `treasury_*` (включая `treasury_reservation`) остаются у AGENT-02. Проводки модули `requests`/`accountable` создают только через сервисы главной книги.
- **Фактические имена таблиц безопасности (реализовано).** `identity_user` (роль и компания — в самой записи; частичный `UNIQUE(company_id) WHERE role='CEO' AND is_active`), `identity_totp_device` (секрет зашифрован ключом из окружения), `identity_recovery_code` (только HMAC-хеш), `identity_user_session` (хеш ключа сессии, IP, устройство, время бездействия), `identity_login_attempt` (журнал входов, только вставка), `audit_event` (хеш-цепочка). Они заменяют проектные имена `identity_membership`, `identity_login_event`, `identity_security_event`, `audit_audit_log`: события безопасности пишутся в `audit_event` с действиями `security.*`. У роли `fin_app` на таблицах с триггером неизменяемости отозваны `DELETE` и `TRUNCATE` автоматически (после миграций).

## 7. Открытые вопросы и противоречия

1. **Отрицательный остаток банка**: допускается ли овердрафт по банковским счетам? По умолчанию предложен запрет (лимит 0).
2. **Колонка `is_confidential` у проводки целиком**: передача «домашняя касса → офисная касса» затрагивает и 1010, и 1040/1020. Кассир должен видеть входящую сумму, но не источник. Решение — проекция `treasury_incoming_transfer` (п. 5.3.4); требуется подтверждение, что кассиру достаточно видеть «получено от генерального директора».
3. **`receivables` и `loans` только для CEO на уровне RLS**: по ТЗ поступления от заказчиков видит только директор; про займы явного правила нет — предложено закрыть так же. Подтвердить.
4. **Расхождение с каноном**: в `CLAUDE.md` тип счёта подотчёта — счёт 1100 с аналитикой `employee_id`, а ТЗ (раздел 8) называет «Подотчётные средства сотрудников» денежным счётом. Предложено: `money_account.kind='ACCOUNTABLE'` создаётся по одному на сотрудника и валюту и привязан к счёту 1100 — тогда выполняются оба требования. Нужна фиксация в каноне (решение ORCHESTRATOR / AGENT-02).
5. **Хранение сумм документа для частично распределённых документов** в разных валютах — пересчёт по курсу даты документа или даты оплаты (решение AGENT-02).
6. **v0.2. Идентификаторы API**: контракт требует UUID v7; в схеме `public_id UUID`. Предлагается генерировать `public_id` как UUID v7 на стороне приложения (PostgreSQL 16 не имеет встроенной функции).
7. **v0.2. Кэш остатка**: `FINANCIAL_MODEL.md` называет его `money_account.balance_cached`, схема — отдельной таблицей `money_account_balance` (меньше конфликтов блокировок). Нужна единая формулировка (AGENT-02).
8. **v0.2. Подотчёт**: канон §6a требует `money_account.kind='ACCOUNTABLE'` на сотрудника и валюту; `FINANCIAL_MODEL.md` §2.3 для 1100 требует только `employee_id`. Схема хранит обе аналитики; обязательность `money_account_id` для 1100 должен зафиксировать AGENT-02.

## 8. Фактическая схема после миграций (сверка AGENT-01, 12.12.2026)

Источник — чистая база после `manage.py migrate` всех модулей интеграционной ветки (не документ и не модели). Колонки «RLS / FORCE» — включена ли построчная защита и принудительна ли она для владельца; «Политик» и «Триггеров» — число в каталоге PostgreSQL. Таблицы Django (`django_*`, `auth_*`) не показаны.

Итого: **77 таблиц**; все, кроме справочника `core_currency` (общий для всех компаний, запись у роли приложения отозвана), под RLS с FORCE.

### 8.1. Миграции по модулям

| Модуль | Миграции |
|---|---|
| `accountable` | 2: последняя `0002_rls` |
| `adjustments` | 2: последняя `0002_db_invariants` |
| `audit` | 3: последняя `0003_protect` |
| `core` | 8: последняя `0008_system_company_ids` |
| `counterparties` | 2: последняя `0002_rls` |
| `documents` | 3: последняя `0003_constraint_name` |
| `expenses` | 2: последняя `0002_rls` |
| `identity` | 6: последняя `0006_foreign_credentials_guard` |
| `ledger` | 5: последняя `0005_history_actual_balance` |
| `loans` | 2: последняя `0002_rls` |
| `notifications` | 2: последняя `0002_rls` |
| `payroll` | 4: последняя `0004_corrections_rls` |
| `projects` | 2: последняя `0002_rls` |
| `receivables` | 2: последняя `0002_rls` |
| `recurring` | 2: последняя `0002_rls` |
| `requests` | 5: последняя `0005_operation_reversal_rls` |
| `treasury` | 8: последняя `0008_transfer_hidden_side` |

### 8.2. Таблицы

| Таблица | Колонок | RLS / FORCE | Политик | Триггеров | В разделах 1–7 | Колонки |
|---|---|---|---|---|---|---|
| `accountable_issue` | 16 | да / да | 1 | 0 | да | id, from_account_id, money_account_id, currency, amount, received_amount, status, transfer_id, purpose, report_due_on, created_at, idempotency_key, company_id, employee_id, issued_by_id, request_id |
| `accountable_return` | 14 | да / да | 1 | 0 | да | id, money_account_id, to_account_id, currency, amount, received_amount, status, transfer_id, created_at, idempotency_key, company_id, employee_id, receiver_id, request_id |
| `adjustments_adjustment_request` | 21 | да / да | 2 | 1 | **нет** | id, number, target_type, target_id, kind, status, reason, original_data, corrected_data, requested_at, decided_at, decision_comment, self_approved, posted_at, reversal_entry_id, result_entry_id, is_confidential, idempotency_key, company_id, decided_by_id, requested_by_id |
| `audit_event` | 13 | да / да | 1 | 2 | да | id, seq, created_at, actor_id, actor_role, action, object_type, object_id, data, ip, prev_hash, hash, company_id |
| `core_company` | 6 | да / да | 2 | 0 | да | id, name, short_name, base_currency, is_active, created_at |
| `core_company_settings` | 9 | да / да | 3 | 0 | **нет** | id, accountant_self_close_limit, cash_day_close_time, transfer_confirm_hours, accountable_report_days, budget_warn_threshold_pct, company_id, fx_exchange_limit_per_day, fx_exchange_limit_per_operation |
| `core_currency` | 3 | нет / нет | 0 | 0 | да | code, name, is_active |
| `core_fx_rate` | 8 | да / да | 2 | 2 | да | id, rate, rate_date, source, created_at, company_id, created_by_id, currency_id |
| `core_idempotency_record` | 8 | да / да | 1 | 0 | **нет** | id, key, fingerprint, response_status, response_body, created_at, company_id, created_by_id |
| `core_sequence` | 5 | да / да | 1 | 0 | **нет** | id, key, year, value, company_id |
| `counterparties_customer` | 15 | да / да | 1 | 0 | **нет** | id, name, short_name, tax_id, contact_person, phone, email, address, notes, is_active, created_at, updated_at, idempotency_key, company_id, created_by_id |
| `counterparties_supplier` | 17 | да / да | 1 | 0 | **нет** | id, name, short_name, tax_id, contact_person, phone, email, address, notes, is_active, created_at, updated_at, idempotency_key, payment_terms_days, company_id, created_by_id, default_currency_id |
| `documents_document` | 18 | да / да | 2 | 1 | да | id, doc_type, number, doc_date, received_on, confirms_receipt, total_amount, content_hash, verification_status, verified_at, reject_reason, is_confidential, created_at, company_id, currency_id, supplier_id, uploaded_by_id, verified_by_id |
| `documents_document_allocation` | 8 | да / да | 1 | 1 | да | id, target_type, target_id, amount, created_at, company_id, created_by_id, document_id |
| `documents_download_link` | 8 | да / да | 1 | 0 | **нет** | id, token_hash, expires_at, used_at, created_at, company_id, user_id, file_id |
| `documents_stored_file` | 15 | да / да | 2 | 1 | да | id, owner_type, owner_id, original_name, storage_key, sha256, size, mime, av_status, is_confidential, is_locked, created_at, company_id, document_id, uploaded_by_id |
| `expenses_category` | 9 | да / да | 1 | 0 | **нет** | id, code, name, kind, budget_item, is_capital_asset, is_active, sort_order, company_id |
| `expenses_required_document_rule` | 8 | да / да | 1 | 0 | **нет** | id, doc_type, requirement, payment_form, min_amount, max_amount, category_id, company_id |
| `identity_login_attempt` | 9 | да / да | 3 | 2 | да | id, email, stage, success, reason, ip, user_agent, created_at, user_id |
| `identity_recovery_code` | 5 | да / да | 2 | 1 | да | id, code_hash, used_at, created_at, user_id |
| `identity_totp_device` | 6 | да / да | 2 | 1 | да | id, secret_encrypted, confirmed_at, last_counter, created_at, user_id |
| `identity_user` | 13 | да / да | 2 | 2 | да | password, last_login, id, email, full_name, role, is_active, language, created_at, company_id, last_recovery_at, must_change_password, sensitive_locked_until |
| `identity_user_session` | 10 | да / да | 2 | 1 | да | id, key_hash, ip, user_agent, created_at, last_seen_at, mfa_passed_at, ended_at, end_reason, user_id |
| `ledger_account` | 7 | да / да | 2 | 3 | да | id, code, name, type, is_confidential, is_money, company_id |
| `ledger_entry_line` | 23 | да / да | 2 | 4 | да | id, line_no, account_code, side, currency, amount, fx_rate, fx_rate_source, fx_rate_date, amount_base, entry_date, is_confidential, money_account_id, employee_id, counterparty_id, project_id, budget_item, expense_category_id, payment_request_id, loan_id, account_id, company_id, entry_id |
| `ledger_fiscal_period` | 12 | да / да | 1 | 2 | да | id, period_type, start_date, end_date, status, money_account_id, closed_at, reopened_at, reopen_reason, closed_by_id, company_id, reopened_by_id |
| `ledger_history_actual_balance` | 13 | да / да | 2 | 0 | **нет** | id, as_of, account_code, currency, money_account_id, counterparty_id, employee_id, amount, note, updated_at, is_confidential, company_id, entered_by_id |
| `ledger_journal_entry` | 24 | да / да | 2 | 4 | да | id, number, fiscal_year, entry_date, fact_date, posted_at, operation_type, status, source_type, source_id, idempotency_key, fingerprint, description, adjustment_id, is_confidential, is_historical, doc_confirmation, import_batch_id, approved_by_id, company_id, created_by_id, reversal_of_id, reversed_by_id, lines_sealed |
| `ledger_opening_source` | 10 | да / да | 1 | 2 | да | id, mode, updated_at, company_id, provisional_entry_id, import_batch_id, reason, switch_key, switched_at, switched_by_id |
| `loans_loan` | 25 | да / да | 2 | 0 | **нет** | id, number, lender, lender_kind, contract_number, principal, currency, interest_method, interest_rate, fixed_interest, issued_at, due_date, drawn_total, principal_repaid, interest_accrued, interest_paid, principal_base, interest_base, accrued_to, comment, is_confidential, created_at, idempotency_key, company_id, created_by_id |
| `loans_operation` | 15 | да / да | 2 | 2 | **нет** | id, kind, amount, amount_base, op_date, period_from, money_account_id, comment, is_confidential, created_at, batch_key, company_id, created_by_id, entry_id, loan_id |
| `loans_schedule_line` | 7 | да / да | 2 | 0 | **нет** | id, due_date, principal, interest, is_confidential, company_id, loan_id |
| `notifications_notification` | 12 | да / да | 5 | 1 | да | id, kind, severity, params, object_type, object_id, is_confidential, dedup_key, created_at, read_at, company_id, recipient_id |
| `payroll_accrual_reversal` | 9 | да / да | 3 | 2 | **нет** | id, accrual_round, adjustment_id, reason, is_confidential, created_at, company_id, reversed_by_id, sheet_id |
| `payroll_advance` | 13 | да / да | 3 | 2 | **нет** | id, amount, offset_total, money_account_id, paid_on, comment, is_confidential, created_at, idempotency_key, company_id, employee_id, entry_id, paid_by_id |
| `payroll_employee` | 12 | да / да | 3 | 0 | **нет** | id, full_name, position, department, pay_scheme, is_active, is_confidential, created_at, idempotency_key, company_id, created_by_id, user_id |
| `payroll_employee_rate` | 8 | да / да | 3 | 2 | **нет** | id, valid_from, amount, is_confidential, created_at, company_id, employee_id, set_by_id |
| `payroll_payout` | 13 | да / да | 3 | 2 | да | id, amount, money_account_id, paid_on, batch_key, is_confidential, created_at, company_id, employee_id, entry_id, line_id, paid_by_id, sheet_id |
| `payroll_payout_reversal` | 9 | да / да | 3 | 2 | **нет** | id, adjustment_id, reason, is_confidential, created_at, company_id, payout_id, reversal_entry_id, reversed_by_id |
| `payroll_sheet` | 20 | да / да | 3 | 0 | да | id, number, period, scope, status, created_at, submitted_at, approved_at, return_comment, budget_overrun, is_confidential, idempotency_key, accrual_entry_id, approved_by_id, bonus_entry_id, company_id, created_by_id, deduction_entry_id, offset_entry_id, accrual_round |
| `payroll_sheet_line` | 15 | да / да | 3 | 0 | **нет** | id, period, pay_scheme, days, accrued, bonus, deduction, deduction_kind, deduction_reason, advance_offset, paid, is_confidential, company_id, employee_id, sheet_id |
| `payroll_sheet_line_project` | 7 | да / да | 3 | 0 | **нет** | id, days, amount, is_confidential, company_id, line_id, project_id |
| `payroll_timesheet` | 12 | да / да | 2 | 0 | **нет** | id, period, status, created_at, submitted_at, accepted_at, return_comment, idempotency_key, accepted_by_id, company_id, created_by_id, sheet_id |
| `payroll_timesheet_import` | 8 | да / да | 2 | 0 | **нет** | id, file_sha256, file_name, rows, created_at, company_id, imported_by_id, timesheet_id |
| `payroll_timesheet_line` | 7 | да / да | 2 | 0 | **нет** | id, work_date, days, company_id, employee_id, project_id, timesheet_id |
| `projects_budget` | 10 | да / да | 1 | 0 | **нет** | id, version, status, warn_threshold_pct, approved_at, created_at, idempotency_key, approved_by_id, company_id, project_id |
| `projects_budget_line` | 5 | да / да | 1 | 0 | да | id, budget_item, amount, budget_id, company_id |
| `projects_budget_overrun_approval` | 10 | да / да | 1 | 2 | **нет** | id, budget_item, payment_request_id, amount, reason, created_at, idempotency_key, approved_by_id, company_id, project_id |
| `projects_contract` | 10 | да / да | 1 | 0 | **нет** | id, number, signed_on, amount, payment_terms, created_at, idempotency_key, company_id, currency_id, project_id |
| `projects_contract_amendment` | 10 | да / да | 1 | 0 | **нет** | id, number, signed_on, new_amount, description, created_at, idempotency_key, company_id, contract_id, created_by_id |
| `projects_contract_stage` | 11 | да / да | 1 | 0 | да | id, position, name, stage_type, amount, due_condition, due_days, due_date, idempotency_key, company_id, contract_id |
| `projects_project` | 11 | да / да | 1 | 0 | **нет** | id, code, name, status, description, status_reason, created_at, idempotency_key, company_id, created_by_id, customer_id |
| `receivables_customer_receipt` | 25 | да / да | 2 | 2 | да | id, amount, currency, amount_base, comment, created_at, is_confidential, idempotency_key, number, kind, method, money_account_id, received_on, receivable_part, receivable_base, advance_part, advance_base, advance_entry_id, company_id, contract_id, created_by_id, customer_id, payment_entry_id, project_id, stage_id |
| `receivables_customer_refund` | 16 | да / да | 2 | 2 | да | id, amount, currency, amount_base, comment, created_at, is_confidential, idempotency_key, money_account_id, refunded_on, company_id, contract_id, created_by_id, customer_id, entry_id, project_id |
| `receivables_work_acceptance` | 22 | да / да | 2 | 2 | да | id, amount, currency, amount_base, comment, created_at, is_confidential, idempotency_key, number, accepted_on, document_id, offset_amount, offset_advance_base, offset_receivable_base, company_id, contract_id, created_by_id, customer_id, entry_id, offset_entry_id, project_id, stage_id |
| `recurring_occurrence` | 9 | да / да | 2 | 0 | **нет** | id, period_start, due_date, auto_approved, note, created_at, company_id, payment_request_id, schedule_id |
| `recurring_schedule` | 25 | да / да | 2 | 0 | да | id, number, title, payee, budget_item, amount, approved_limit, currency, periodicity, pay_day, required_doc_types, valid_from, valid_to, status, created_at, approved_at, status_comment, idempotency_key, approved_by_id, company_id, created_by_id, expense_category_id, project_id, responsible_id, supplier_id |
| `requests_approval_event` | 9 | да / да | 1 | 2 | да | id, action, comment, amount_before, amount_after, created_at, actor_id, company_id, request_id |
| `requests_document` | 12 | да / да | 1 | 0 | **нет** | id, document_id, file_sha256, doc_type, number, document_date, amount, currency, created_at, company_id, registered_by_id, supplier_id |
| `requests_document_allocation` | 14 | да / да | 1 | 0 | **нет** | id, amount, confirms_receipt, received_on, status, verified_at, comment, idempotency_key, created_at, company_id, registered_by_id, verified_by_id, request_id, document_id |
| `requests_expense_recognition` | 13 | да / да | 1 | 2 | да | id, amount, currency, amount_base, account_code, fact_date, entry_date, created_at, allocation_id, company_id, entry_id, recognized_by_id, request_id |
| `requests_operation_reversal` | 18 | да / да | 2 | 2 | **нет** | id, kind, amount, amount_base, unoffset_amount, adjustment_id, reason, is_confidential, created_at, company_id, original_entry_id, payment_id, recognition_id, refund_id, request_id, reversal_entry_id, reversed_by_id, unoffset_entry_id |
| `requests_payment` | 19 | да / да | 2 | 2 | **нет** | id, amount, currency, amount_base, money_account_id, source_kind, supplier_id, paid_on, over_limit, violation_reason, duplicate_confirmed, comment, is_confidential, idempotency_key, created_at, company_id, entry_id, paid_by_id, request_id |
| `requests_payment_request` | 45 | да / да | 1 | 0 | да | id, number, created_at, budget_item, purpose, currency, requested_amount, approved_amount, base_rate, due_date, priority, comment, approval_status, payment_status, document_status, is_closed, closed_at, close_mode, funding_mode, approved_at, paid_total, refunded_total, recognized_total, offset_total, paid_base, recognized_base, prepaid_base, payable_base, has_over_limit, budget_overrun, idempotency_key, approved_by_id, closed_by_id, company_id, expense_category_id, initiator_id, project_id, responsible_id, supplier_id, additional_request_reason, additional_requested_amount, additional_requested_at, additional_requested_by_id, verification_requested_at, verification_requested_by_id |
| `requests_payment_request_item` | 11 | да / да | 1 | 0 | **нет** | id, position, name, manufacturer, model, quantity, unit, price, total, company_id, request_id |
| `requests_supplier_offset` | 7 | да / да | 1 | 2 | да | id, seq, amount, created_at, company_id, entry_id, request_id |
| `requests_supplier_refund` | 15 | да / да | 1 | 2 | **нет** | id, amount, currency, amount_base, money_account_id, target_kind, must_return_to_cash, received_on, comment, idempotency_key, created_at, company_id, entry_id, received_by_id, request_id |
| `treasury_cash_reconciliation` | 22 | да / да | 2 | 2 | да | id, day, opening, received, issued, paid, returned, fx_in, fx_out, other_in, other_out, calculated, actual, difference, explanation, status, created_at, is_confidential, idempotency_key, company_id, confirmed_by_id, money_account_id |
| `treasury_fx_exchange` | 19 | да / да | 2 | 2 | **нет** | id, amount_from, amount_to, actual_rate, carrying_base, realized_difference, fee, fee_currency, exchanged_at, comment, is_confidential, idempotency_key, created_at, company_id, entry_id, fee_entry_id, responsible_id, from_account_id, to_account_id |
| `treasury_fx_revaluation` | 15 | да / да | 2 | 2 | да | id, as_of, currency, rate, rate_source, rate_date, trigger, gain_total, loss_total, items, created_at, idempotency_key, is_confidential, company_id, created_by_id |
| `treasury_money_account` | 12 | да / да | 2 | 2 | да | id, kind, name, currency, ledger_code, employee_id, is_confidential, is_active, last_reconciled_at, created_at, company_id, responsible_user_id |
| `treasury_money_account_balance` | 7 | да / да | 2 | 2 | да | id, balance, balance_base, is_confidential, company_id, money_account_id, updated_entry_id |
| `treasury_reconciliation_note` | 7 | да / да | 2 | 2 | **нет** | id, text, created_at, is_confidential, author_id, company_id, reconciliation_id |
| `treasury_reservation` | 12 | да / да | 1 | 2 | да | id, payment_request_id, currency, initial_amount, amount, funding_mode, status, money_account_id, created_at, released_at, company_id, created_by_id |
| `treasury_reservation_event` | 8 | да / да | 1 | 2 | **нет** | id, delta, reason, entry_id, created_at, company_id, created_by_id, reservation_id |
| `treasury_transfer` | 31 | да / да | 2 | 2 | да | id, number, kind, to_ceo, from_confidential, to_confidential, currency, amount, amount_base, received_amount, purpose, comment, status, created_at, sent_at, confirmed_at, payment_request_id, is_confidential, idempotency_key, send_key, confirm_key, discrepancy_resolution, resolved_at, company_id, created_by_id, from_account_id, receive_entry_id, receiver_id, send_entry_id, sender_id, to_account_id |
| `treasury_transfer_hidden_side` | 5 | да / да | 2 | 2 | **нет** | id, company_id, from_account_id, to_account_id, transfer_id |

### 8.3. Расхождения документа и базы

**Таблицы есть в базе, но не описаны в разделах 1–7 (39):** `adjustments_adjustment_request`, `core_company_settings`, `core_idempotency_record`, `core_sequence`, `counterparties_customer`, `counterparties_supplier`, `documents_download_link`, `expenses_category`, `expenses_required_document_rule`, `ledger_history_actual_balance`, `loans_loan`, `loans_operation`, `loans_schedule_line`, `payroll_accrual_reversal`, `payroll_advance`, `payroll_employee`, `payroll_employee_rate`, `payroll_payout_reversal`, `payroll_sheet_line`, `payroll_sheet_line_project`, `payroll_timesheet`, `payroll_timesheet_import`, `payroll_timesheet_line`, `projects_budget`, `projects_budget_overrun_approval`, `projects_contract`, `projects_contract_amendment`, `projects_project`, `recurring_occurrence`, `requests_document`, `requests_document_allocation`, `requests_operation_reversal`, `requests_payment`, `requests_payment_request_item`, `requests_supplier_refund`, `treasury_fx_exchange`, `treasury_reconciliation_note`, `treasury_reservation_event`, `treasury_transfer_hidden_side`. Владельцы модулей описывают их назначение; состав колонок — в таблице 8.2.

**Имена из разделов 1–7, которых нет в базе — запланировано на T2/T3, не реализовано (24):** `ai_chat_message`, `ai_chat_session`, `ai_check`, `ai_check_result`, `ai_check_run`, `ai_daily_report`, `ai_extraction`, `ai_finding`, `ai_report`, `ai_request_log`, `ai_run`, `ai_settings`, `ai_usage_daily`, `catalog_merge_proposal`, `catalog_purchase_record`, `director_operation`, `expenses_admin_allocation_method`, `expenses_admin_budget`, `expenses_fixed_asset`, `importer_import_batch`, `notifications_preference`, `notifications_telegram_link`, `receivables_expected_receipt`, `reports_export_job`.

**Имена из разделов 1–7, которых нет в базе — реализовано под другим именем или иначе (19):** `audit_audit_log`, `audit_log`, `core_company_setting`, `identity_login_event`, `identity_membership`, `identity_security_event`, `identity_user_grant`, `payables_supplier_advance`, `payables_supplier_payment_allocation`, `payroll_line`, `payroll_payroll_line`, `payroll_payroll_payout`, `payroll_rate_history`, `payroll_salary_advance`, `receivables_advance_offset`, `requests_assignment`, `requests_request_payment`, `requests_request_refund`, `treasury_incoming_transfer`. Например: строки и выплаты ведомости — `payroll_sheet_line`, `payroll_sheet_line_project`, `payroll_advance`, история ставок — `payroll_employee_rate`; оплаты и возвраты заявки — `requests_payment`, `requests_supplier_refund`; журнал аудита — `audit_event`; события входа — `identity_login_attempt`; зачёт аванса заказчика — проводкой `ADVANCE_OFFSET` без отдельной таблицы. Сопоставление каждого имени проверяют владельцы модулей; разделы 2–7 остаются проектными и этим сверкой не переписаны.

Чужие миграции при сверке не менялись. Повторить сверку: создать пустую базу, `manage.py migrate`, выполнить запрос раздела 8 из истории коммита (каталог `pg_tables`, `information_schema.columns`, `pg_policies`, `pg_trigger`).
