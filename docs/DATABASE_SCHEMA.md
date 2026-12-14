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

**(Закрыто 12–13.12.2026 разделом 9: каждая таблица описана в §9.3.)** Таблицы есть в базе, но не были описаны в разделах 1–7 (39): `adjustments_adjustment_request`, `core_company_settings`, `core_idempotency_record`, `core_sequence`, `counterparties_customer`, `counterparties_supplier`, `documents_download_link`, `expenses_category`, `expenses_required_document_rule`, `ledger_history_actual_balance`, `loans_loan`, `loans_operation`, `loans_schedule_line`, `payroll_accrual_reversal`, `payroll_advance`, `payroll_employee`, `payroll_employee_rate`, `payroll_payout_reversal`, `payroll_sheet_line`, `payroll_sheet_line_project`, `payroll_timesheet`, `payroll_timesheet_import`, `payroll_timesheet_line`, `projects_budget`, `projects_budget_overrun_approval`, `projects_contract`, `projects_contract_amendment`, `projects_project`, `recurring_occurrence`, `requests_document`, `requests_document_allocation`, `requests_operation_reversal`, `requests_payment`, `requests_payment_request_item`, `requests_supplier_refund`, `treasury_fx_exchange`, `treasury_reconciliation_note`, `treasury_reservation_event`, `treasury_transfer_hidden_side`. Владельцы модулей описывают их назначение; состав колонок — в таблице 8.2.

**Имена из разделов 1–7, которых нет в базе — запланировано на T2/T3, не реализовано (24):** `ai_chat_message`, `ai_chat_session`, `ai_check`, `ai_check_result`, `ai_check_run`, `ai_daily_report`, `ai_extraction`, `ai_finding`, `ai_report`, `ai_request_log`, `ai_run`, `ai_settings`, `ai_usage_daily`, `catalog_merge_proposal`, `catalog_purchase_record`, `director_operation`, `expenses_admin_allocation_method`, `expenses_admin_budget`, `expenses_fixed_asset`, `importer_import_batch`, `notifications_preference`, `notifications_telegram_link`, `receivables_expected_receipt`, `reports_export_job`.

**(Сопоставление — §9.2.)** Имена из разделов 1–7, которых нет в базе — реализовано под другим именем или иначе (19): `audit_audit_log`, `audit_log`, `core_company_setting`, `identity_login_event`, `identity_membership`, `identity_security_event`, `identity_user_grant`, `payables_supplier_advance`, `payables_supplier_payment_allocation`, `payroll_line`, `payroll_payroll_line`, `payroll_payroll_payout`, `payroll_rate_history`, `payroll_salary_advance`, `receivables_advance_offset`, `requests_assignment`, `requests_request_payment`, `requests_request_refund`, `treasury_incoming_transfer`. Например: строки и выплаты ведомости — `payroll_sheet_line`, `payroll_sheet_line_project`, `payroll_advance`, история ставок — `payroll_employee_rate`; оплаты и возвраты заявки — `requests_payment`, `requests_supplier_refund`; журнал аудита — `audit_event`; события входа — `identity_login_attempt`; зачёт аванса заказчика — проводкой `ADVANCE_OFFSET` без отдельной таблицы. Сопоставление каждого имени проверяют владельцы модулей; разделы 2–7 остаются проектными и этим сверкой не переписаны.

Чужие миграции при сверке не менялись. Повторить сверку: создать пустую базу, `manage.py migrate`, выполнить запрос раздела 8 из истории коммита (каталог `pg_tables`, `information_schema.columns`, `pg_policies`, `pg_trigger`).

## 9. Каталог фактических таблиц (AGENT-01, 12–13.12.2026)

Источник истины — модели и миграции интеграционной ветки (чистая база после `migrate --database owner`), а не проектные разделы 2–7: схема под документ **не менялась**. Каталог 9.3 сгенерирован командой `python manage.py db_schema_doc` по каталогу PostgreSQL; тест `backend/apps/core/tests/test_schema_doc.py` падает, если в базе появилась таблица, не описанная здесь. Расхождение с §8 («77 таблиц»): §8 не учитывал таблицы Django и таблицы, добавленные после 12.12 (`payroll_settings`, `payroll_sheet_event`, `payroll_withholding`, `receivables_receipt_allocation` и др.).

### 9.1. Сводная ER-диаграмма фактических таблиц (основные связи)

```mermaid
erDiagram
  core_company ||--o{ identity_user : "сотрудники"
  core_company ||--|| core_company_settings : "настройки"
  core_company ||--o{ treasury_money_account : "счета"
  ledger_journal_entry ||--|{ ledger_entry_line : "строки"
  ledger_account ||--o{ ledger_entry_line : "счёт"
  treasury_money_account ||--o{ ledger_entry_line : "аналитика"
  treasury_money_account ||--o{ treasury_transfer : "откуда / куда"
  treasury_transfer ||--o| treasury_transfer_hidden_side : "скрытая сторона"
  requests_payment_request ||--|{ requests_payment_request_item : "позиции"
  requests_payment_request ||--o{ requests_payment : "оплаты"
  requests_payment_request ||--o{ requests_document_allocation : "документы"
  requests_document ||--o{ requests_document_allocation : "распределение"
  requests_document_allocation ||--o| requests_expense_recognition : "признание"
  requests_payment_request ||--o{ treasury_reservation : "резерв"
  treasury_reservation ||--o{ treasury_reservation_event : "история"
  requests_payment_request ||--o{ accountable_issue : "под отчёт"
  projects_project ||--o{ projects_contract : "договоры"
  projects_contract ||--o{ projects_contract_stage : "этапы"
  projects_project ||--o{ projects_budget : "бюджеты"
  projects_budget ||--|{ projects_budget_line : "статьи"
  counterparties_customer ||--o{ receivables_customer_receipt : "поступления"
  receivables_customer_receipt ||--|{ receivables_receipt_allocation : "распределение CEO"
  projects_contract ||--o{ receivables_work_acceptance : "приёмка"
  payroll_employee ||--o{ payroll_sheet_line : "строки"
  payroll_sheet ||--|{ payroll_sheet_line : "ведомость"
  payroll_sheet ||--o{ payroll_withholding : "удержания"
  payroll_timesheet ||--|{ payroll_timesheet_line : "табель"
  adjustments_adjustment_request ||--o| ledger_journal_entry : "сторно"
  core_company ||--o{ audit_event : "журнал"
```

### 9.2. Сопоставление проектных имён с фактическими (19 имён из §8.3)

| Имя в проектных разделах 2–7 | Фактически | Пояснение |
|---|---|---|
| `audit_audit_log`, `audit_log` | `audit_event` | журнал аудита с хеш-цепочкой по компании, только вставка |
| `core_company_setting` | `core_company_settings` | одна строка на компанию (лимит закрытия бухгалтером, лимит удержания и т. п.) |
| `identity_login_event` | `identity_login_attempt` | журнал входов: успех/отказ, IP, устройство; только вставка |
| `identity_membership` | нет таблицы: `identity_user.company_id` + `identity_user.role` | пользователь принадлежит одной компании и имеет одну роль канона §4 |
| `identity_security_event` | `audit_event` (действия `security.*`) | отказы доступа, чужие объекты, отказ в документе — в общем журнале аудита |
| `identity_user_grant` | нет таблицы | права — фиксированная матрица ролей в коде (`policies.py`) + RLS; персональных грантов нет (строгий вариант) |
| `payables_supplier_advance` | сальдо счёта 1210 по заявке/поставщику в `ledger_entry_line` | единый механизм §9.7: оплата без документа — Дт 1210 |
| `payables_supplier_payment_allocation` | `requests_supplier_offset` | зачёт Дт 2010 / Кт 1210 в пределах заявки и поставщика |
| `payroll_line`, `payroll_payroll_line` | `payroll_sheet_line` (+ `payroll_sheet_line_project`) | строка ведомости и её распределение по проектам |
| `payroll_payroll_payout` | `payroll_payout` (+ `payroll_payout_reversal`) | выплата по ведомости и её сторно |
| `payroll_rate_history` | `payroll_employee_rate` | история ставок сотрудника |
| `payroll_salary_advance` | `payroll_advance` | аванс по зарплате (Дт 1220), зачитывается окончательным расчётом (решение №83) |
| `receivables_advance_offset` | нет таблицы: проводка `ADVANCE_OFFSET` + `receivables_receipt_allocation` | распределение поступления решением CEO (№82); зачёт аванса при приёмке — проводкой |
| `requests_assignment` | **не реализовано** | явное назначение заявки исполнителю в T1 не делалось; доступ — по роли и объекту |
| `requests_request_payment` | `requests_payment` | оплата по заявке |
| `requests_request_refund` | `requests_supplier_refund` (поставщик), `accountable_return` (подотчёт) | возвраты разделены по источнику |
| `treasury_incoming_transfer` | `treasury_transfer` + `treasury_transfer_hidden_side` | одна передача с двумя сторонами; скрытая сторона (1005/1010) для не-CEO |

### 9.3. Каталог таблиц

Для каждой таблицы: назначение, связи (внешние ключи), ограничения (UNIQUE/CHECK/EXCLUDE), индексы, изоляция (RLS, FORCE, политики), права роли приложения, триггеры защиты. «Права `fin_app`: … DELETE» у журнальных таблиц не означает возможность удаления: проведённые записи защищены триггерами (`*_guard`, `*_immutable`) и запретом TRUNCATE (тест `test_db_protection.py`).

Всего таблиц: **93**.

#### `accountable_issue`

- Назначение: Выдача денег сотруднику под отчёт (Дт 1100 / Кт деньги) по заявке.
- Модель: `accountable.AccountableIssue`
- Связи: `company_id` → `core_company`, `employee_id` → `identity_user`, `issued_by_id` → `identity_user`, `request_id` → `requests_payment_request`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 6 (`acc_issue_idem_unique`, `accountable_issue_company_id_5daa8245`, `accountable_issue_employee_id_801c2176`, `accountable_issue_issued_by_id_baab4593`, `accountable_issue_request_id_d63e2848`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `accountable_return`

- Назначение: Возврат неизрасходованного подотчёта в кассу (Дт деньги / Кт 1100).
- Модель: `accountable.AccountableReturn`
- Связи: `company_id` → `core_company`, `employee_id` → `identity_user`, `receiver_id` → `identity_user`, `request_id` → `requests_payment_request`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 6 (`acc_return_idem_unique`, `accountable_return_company_id_ddfc4ac8`, `accountable_return_employee_id_bb8eb3f4`, `accountable_return_receiver_id_f90e89ed`, `accountable_return_request_id_46728196`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `adjustments_adjustment_request`

- Назначение: Запрос на корректировку. Проведённые операции исправляются только так (канон §1.3), в том числе для CEO.
- Модель: `adjustments.AdjustmentRequest`
- Связи: `company_id` → `core_company`, `decided_by_id` → `identity_user`, `requested_by_id` → `identity_user`
- Ограничения: CHECK `CHECK ((((decided_by_id IS NULL) AND ((status)::text = 'REQUESTED'::text)) OR ((NOT ((status)::text = 'REQUESTED'::text)) AND (decided_by_id`; CHECK `CHECK ((NOT (reason = ''::text)))`; UNIQUE `UNIQUE (company_id, idempotency_key)`; UNIQUE `UNIQUE (company_id, number)`
- Индексы: 9 (`adjustment_idem_unique`, `adjustment_number_unique`, `adjustment_one_open_per_target`, `adjustments_adjustment_request_company_id_8a9cc156`, `adjustments_adjustment_request_decided_by_id_88d06542`, `adjustments_adjustment_request_requested_by_id_61f56ead`, `adjustments_company_039c72_idx`, `adjustments_company_e9d792_idx`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE
- Триггеры: `adjustments_adjustment_request_guard`

#### `audit_event`

- Назначение: Журнал аудита. Только вставка: UPDATE/DELETE запрещены триггером БД. Хеш-цепочка по компании.
- Модель: `audit.AuditEvent`
- Связи: `company_id` → `core_company`
- Ограничения: UNIQUE `UNIQUE NULLS NOT DISTINCT (company_id, seq)`
- Индексы: 4 (`audit_chain_seq_unique`, `audit_event_company_0af037_idx`, `audit_event_company_id_0993d3dd`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `audit_event_immutable`

#### `auth_group`

- Назначение: Groups are a generic way of categorizing users to apply permissions, or some other label, to those users. A user can belong to any number of groups.
- Модель: `auth.Group`
- Связи: нет
- Ограничения: UNIQUE `UNIQUE (name)`
- Индексы: 3 (`auth_group_name_a6ea08ec_like`, `auth_group_name_key`)
- Изоляция: без `company_id`; RLS выключена; политики: нет
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `auth_group_permissions`

- Назначение: Служебная связь Django групп и прав; не используется.
- Модель: `auth.Group_permissions`
- Связи: `group_id` → `auth_group`, `permission_id` → `auth_permission`
- Ограничения: UNIQUE `UNIQUE (group_id, permission_id)`
- Индексы: 4 (`auth_group_permissions_group_id_b120cbf9`, `auth_group_permissions_group_id_permission_id_0cd325b0_uniq`, `auth_group_permissions_permission_id_84c5c92e`)
- Изоляция: без `company_id`; RLS выключена; политики: нет
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `auth_permission`

- Назначение: The permissions system provides a way to assign permissions to specific users and groups of users.
- Модель: `auth.Permission`
- Связи: `content_type_id` → `django_content_type`
- Ограничения: UNIQUE `UNIQUE (content_type_id, codename)`
- Индексы: 3 (`auth_permission_content_type_id_2f476e4b`, `auth_permission_content_type_id_codename_01ab375a_uniq`)
- Изоляция: без `company_id`; RLS выключена; политики: нет
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `core_company`

- Назначение: Компания — граница изоляции данных (`company_id` + RLS во всех бизнес-таблицах).
- Модель: `core.Company`
- Связи: нет
- Индексы: 1
- Изоляция: без `company_id`; RLS включена, FORCE; политики: `company_isolation` (ALL), `owner_all` (ALL)
- Права `fin_app`: SELECT

#### `core_company_settings`

- Назначение: Настройки компании. Изменяет только CEO; изменения журналируются вызывающим сервисом.
- Модель: `core.CompanySettings`
- Связи: `company_id` → `core_company`
- Ограничения: CHECK `CHECK ((((fx_exchange_limit_per_operation IS NULL) OR (fx_exchange_limit_per_operation >= (0)::numeric)) AND ((fx_exchange_limit_per_day IS `; CHECK `CHECK ((accountable_report_days >= 0))`; CHECK `CHECK ((accountant_self_close_limit >= (0)::numeric))`; CHECK `CHECK ((budget_warn_threshold_pct >= 0))`; CHECK `CHECK ((transfer_confirm_hours >= 0))`; UNIQUE `UNIQUE (company_id)`
- Индексы: 2 (`core_company_settings_company_id_key`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `ceo_write_insert` (INSERT), `ceo_write_update` (UPDATE), `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `core_currency`

- Назначение: Справочник валют (TJS — базовая; USD активна; EUR, RUB, CNY, AED — неактивны).
- Модель: `core.Currency`
- Связи: нет
- Индексы: 2 (`core_currency_code_0c3ee469_like`)
- Изоляция: без `company_id`; RLS выключена; политики: нет
- Права `fin_app`: SELECT

#### `core_fx_rate`

- Назначение: Курс валюты к базовой (TJS). Исторические курсы неизменяемы (триггер БД).
- Модель: `core.FxRate`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`, `currency_id` → `core_currency`
- Ограничения: CHECK `CHECK ((rate > (0)::numeric))`
- Индексы: 6 (`core_fx_rat_company_5b4f99_idx`, `core_fx_rate_company_id_9736cef7`, `core_fx_rate_created_by_id_3d962283`, `core_fx_rate_currency_id_72401604`, `core_fx_rate_currency_id_72401604_like`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `ceo_write_insert` (INSERT), `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `core_fx_rate_immutable`

#### `core_idempotency_record`

- Назначение: Сохранённый ответ командного POST: (компания, ключ) → отпечаток запроса и ответ.
- Модель: `core.IdempotencyRecord`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`
- Ограничения: CHECK `CHECK ((response_status >= 0))`; UNIQUE `UNIQUE (company_id, key)`
- Индексы: 4 (`core_idempotency_record_company_id_614b050d`, `core_idempotency_record_created_by_id_71a809a3`, `idempotency_key_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `core_sequence`

- Назначение: Нумератор документов: (компания, ключ, год) → последнее выданное значение.
- Модель: `core.Sequence`
- Связи: `company_id` → `core_company`
- Ограничения: CHECK `CHECK ((year >= 0))`; UNIQUE `UNIQUE (company_id, key, year)`
- Индексы: 3 (`core_sequence_company_id_ecbd961c`, `sequence_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `counterparties_customer`

- Назначение: Заказчик. Доступ — только CEO (поступления от заказчиков конфиденциальны).
- Модель: `counterparties.Customer`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`
- Индексы: 5 (`counterparties_customer_company_id_69870af3`, `counterparties_customer_created_by_id_e71074d3`, `customer_idem_unique`, `customer_name_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `counterparties_supplier`

- Назначение: Поставщик. Задолженность и история закупок считаются модулями payables/requests.
- Модель: `counterparties.Supplier`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`, `default_currency_id` → `core_currency`
- Ограничения: CHECK `CHECK ((payment_terms_days >= 0))`
- Индексы: 7 (`counterparties_supplier_company_id_4bf83944`, `counterparties_supplier_created_by_id_94070aa5`, `counterparties_supplier_default_currency_id_c2c7eb7c`, `counterparties_supplier_default_currency_id_c2c7eb7c_like`, `supplier_idem_unique`, `supplier_name_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `django_content_type`

- Назначение: Служебный реестр типов моделей Django.
- Модель: `contenttypes.ContentType`
- Связи: нет
- Ограничения: UNIQUE `UNIQUE (app_label, model)`
- Индексы: 2 (`django_content_type_app_label_model_76bd3d3b_uniq`)
- Изоляция: без `company_id`; RLS выключена; политики: нет
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `django_migrations`

- Назначение: Журнал применённых миграций Django.
- Связи: нет
- Индексы: 1
- Изоляция: без `company_id`; RLS выключена; политики: нет
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `django_session`

- Назначение: Django provides full support for anonymous sessions. The session framework lets you store and retrieve arbitrary data on a per-site-visitor basis. It stores data on the server side and abstracts the sending and receiving of cookies. Cookies contain a session ID -- not the data itself.
- Модель: `sessions.Session`
- Связи: нет
- Индексы: 3 (`django_session_expire_date_a5c62663`, `django_session_session_key_c0390e0f_like`)
- Изоляция: без `company_id`; RLS выключена; политики: нет
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `documents_document`

- Назначение: Первичный документ. После проверки (VERIFIED) реквизиты неизменяемы (триггер БД).
- Модель: `documents.Document`
- Связи: `company_id` → `core_company`, `currency_id` → `core_currency`, `supplier_id` → `counterparties_supplier`, `uploaded_by_id` → `identity_user`, `verified_by_id` → `identity_user`
- Ограничения: CHECK `CHECK (((NOT (((verification_status)::text = 'VERIFIED'::text) AND confirms_receipt)) OR (received_on IS NOT NULL)))`; CHECK `CHECK (((NOT ((verification_status)::text = 'VERIFIED'::text)) OR ((verified_by_id IS NOT NULL) AND (verified_at IS NOT NULL))))`; CHECK `CHECK (((verification_status)::text = ANY ((ARRAY['REGISTERED'::character varying, 'VERIFIED'::character varying, 'REJECTED'::character vary`; CHECK `CHECK ((total_amount > (0)::numeric))`
- Индексы: 9 (`documents_d_company_26dc87_idx`, `documents_d_company_489cba_idx`, `documents_document_company_id_a2323c19`, `documents_document_currency_id_08d4bf80`, `documents_document_currency_id_08d4bf80_like`, `documents_document_supplier_id_b7d37066`, `documents_document_uploaded_by_id_cc1ba81a`, `documents_document_verified_by_id_61af1fc4`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE
- Триггеры: `documents_document_guard`

#### `documents_document_allocation`

- Назначение: Распределение суммы документа на объект учёта (заявку). Сумма распределений ≤ суммы документа.
- Модель: `documents.DocumentAllocation`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`, `document_id` → `documents_document`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (document_id, target_type, target_id)`
- Индексы: 6 (`allocation_target_unique`, `documents_d_company_2bd7b9_idx`, `documents_document_allocation_company_id_f58c793c`, `documents_document_allocation_created_by_id_28010a8e`, `documents_document_allocation_document_id_f41f3636`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE
- Триггеры: `documents_allocation_check`

#### `documents_download_link`

- Назначение: Одноразовая короткоживущая ссылка на файл. Хранится только хеш токена; привязана к пользователю.
- Модель: `documents.DownloadLink`
- Связи: `company_id` → `core_company`, `file_id` → `documents_stored_file`, `user_id` → `identity_user`
- Ограничения: UNIQUE `UNIQUE (token_hash)`
- Индексы: 6 (`documents_download_link_company_id_7a8bc651`, `documents_download_link_file_id_edcb3285`, `documents_download_link_token_hash_cab7d964_like`, `documents_download_link_token_hash_key`, `documents_download_link_user_id_1b5d4911`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `documents_stored_file`

- Назначение: Файл в защищённом хранилище. Содержимое неизменяемо; закреплённый (is_locked) файл неудаляем.
- Модель: `documents.StoredFile`
- Связи: `company_id` → `core_company`, `document_id` → `documents_document`, `uploaded_by_id` → `identity_user`
- Ограничения: CHECK `CHECK ((size > 0))`; UNIQUE `UNIQUE (storage_key)`
- Индексы: 8 (`documents_s_company_cb9911_idx`, `documents_s_company_fb25d7_idx`, `documents_stored_file_company_id_40fc3edf`, `documents_stored_file_document_id_ae9be80a`, `documents_stored_file_storage_key_f3fc48ab_like`, `documents_stored_file_storage_key_key`, `documents_stored_file_uploaded_by_id_cd969994`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE
- Триггеры: `documents_stored_file_guard`

#### `expenses_admin_budget`

- Назначение: Версия административного бюджета на год (TJS): план по категориям ADMINISTRATIVE и месяцам. Проводок не создаёт. Действует ровно одна утверждённая версия на год; утверждает только CEO. Видит только CEO (RBAC_MATRIX §3: «Бюджеты проектов и административный бюджет» — CEO).
- Модель: `expenses.AdminBudget`
- Связи: `approved_by_id` → `identity_user`, `company_id` → `core_company`
- Ограничения: CHECK `CHECK (((year >= 2026) AND (year <= 2100)))`; CHECK `CHECK ((version >= 0))`; CHECK `CHECK ((year >= 0))`; CHECK `CHECK (is_confidential)`; UNIQUE `UNIQUE (company_id, year, version)`
- Индексы: 7 (`admin_budget_idem_unique`, `admin_budget_one_approved_per_year`, `admin_budget_one_draft_per_year`, `admin_budget_version_unique`, `expenses_admin_budget_approved_by_id_58a398cd`, `expenses_admin_budget_company_id_7a1d7a1a`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `expenses_admin_budget_line`

- Назначение: —
- Модель: `expenses.AdminBudgetLine`
- Связи: `budget_id` → `expenses_admin_budget`, `category_id` → `expenses_category`, `company_id` → `core_company`
- Ограничения: CHECK `CHECK (((month >= 1) AND (month <= 12)))`; CHECK `CHECK ((amount >= (0)::numeric))`; CHECK `CHECK ((month >= 0))`; CHECK `CHECK (is_confidential)`; UNIQUE `UNIQUE (budget_id, category_id, month)`
- Индексы: 5 (`admin_budget_line_unique`, `expenses_admin_budget_line_budget_id_97280233`, `expenses_admin_budget_line_category_id_e4d11f5a`, `expenses_admin_budget_line_company_id_ca8dbe28`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `expenses_category`

- Назначение: Категории административных расходов (аналитика `expense_category_id` счёта 6010).
- Модель: `expenses.ExpenseCategory`
- Связи: `company_id` → `core_company`
- Ограничения: CHECK `CHECK ((sort_order >= 0))`; UNIQUE `UNIQUE (company_id, code)`
- Индексы: 3 (`expense_category_code_unique`, `expenses_category_company_id_1fffbbbd`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `expenses_required_document_rule`

- Назначение: Строка матрицы обязательных документов (WORKFLOWS.md §5.2). Изменяет только CEO.
- Модель: `expenses.RequiredDocumentRule`
- Связи: `category_id` → `expenses_category`, `company_id` → `core_company`
- Ограничения: UNIQUE `UNIQUE (company_id, category_id, doc_type, payment_form)`
- Индексы: 4 (`expenses_required_document_rule_category_id_fac37537`, `expenses_required_document_rule_company_id_50dfa098`, `required_doc_rule_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `identity_ended_session_key`

- Назначение: Реестр хешей ключей завершённых сессий (D-48): ключ завершённой сессии повторно не используется; роль приложения — только чтение и вставка.
- Связи: нет
- Индексы: 1
- Изоляция: без `company_id`; RLS выключена; политики: нет
- Права `fin_app`: SELECT, INSERT

#### `identity_login_attempt`

- Назначение: Журнал входов: успех и отказ, IP, устройство. Только вставка.
- Модель: `identity.LoginAttempt`
- Связи: `user_id` → `identity_user`
- Индексы: 4 (`identity_lo_created_1fded3_idx`, `identity_lo_user_id_c21ffb_idx`, `identity_login_attempt_user_id_e6a63467`)
- Изоляция: без `company_id`; RLS включена, FORCE; политики: `attempt_insert` (INSERT), `attempt_select` (SELECT), `owner_all` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `identity_login_attempt_immutable`

#### `identity_recovery_code`

- Назначение: Одноразовый резервный код. Хранится только HMAC-хеш.
- Модель: `identity.RecoveryCode`
- Связи: `user_id` → `identity_user`
- Ограничения: UNIQUE `UNIQUE (code_hash)`
- Индексы: 4 (`identity_recovery_code_code_hash_664a77cc_like`, `identity_recovery_code_code_hash_key`, `identity_recovery_code_user_id_2eb2542c`)
- Изоляция: без `company_id`; RLS включена, FORCE; политики: `owner_all` (ALL), `user_company` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE
- Триггеры: `identity_recovery_code_foreign_credentials_guard`, `recovery_code_mfa_integrity`, `recovery_code_not_used`, `recovery_code_register_use`

#### `identity_totp_device`

- Назначение: Второй фактор (TOTP). Секрет хранится только в зашифрованном виде (ключ — из окружения).
- Модель: `identity.TOTPDevice`
- Связи: `user_id` → `identity_user`
- Ограничения: UNIQUE `UNIQUE (user_id)`
- Индексы: 2 (`identity_totp_device_user_id_key`)
- Изоляция: без `company_id`; RLS включена, FORCE; политики: `owner_all` (ALL), `user_company` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE
- Триггеры: `identity_totp_device_foreign_credentials_guard`, `totp_device_mfa_integrity`

#### `identity_used_recovery_code`

- Назначение: Реестр хешей использованных резервных кодов 2FA (D-51): использованный код повторно не выпускается; роль приложения — только чтение и вставка.
- Связи: нет
- Индексы: 1
- Изоляция: без `company_id`; RLS выключена; политики: нет
- Права `fin_app`: SELECT, INSERT

#### `identity_user`

- Назначение: Индивидуальная учётная запись. Суперпользователей и скрытых администраторов нет.
- Модель: `identity.User`
- Связи: `company_id` → `core_company`
- Ограничения: CHECK `CHECK (((role)::text = ANY ((ARRAY['CEO'::character varying, 'CASHIER'::character varying, 'ACCOUNTANT'::character varying, 'CHIEF_ENGINEER'`; UNIQUE `UNIQUE (email)`
- Индексы: 5 (`identity_user_company_id_d269d59f`, `identity_user_email_65af1202_like`, `identity_user_email_key`, `one_active_ceo`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `owner_all` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE
- Триггеры: `identity_user_foreign_credentials_guard`, `identity_user_write_guard`

#### `identity_user_session`

- Назначение: Учёт сессий: список, принудительное завершение, тайм-аут бездействия. Ключ сессии — только хеш.
- Модель: `identity.UserSession`
- Связи: `user_id` → `identity_user`
- Ограничения: UNIQUE `UNIQUE (key_hash)`
- Индексы: 5 (`identity_us_user_id_2e6852_idx`, `identity_user_session_key_hash_166ad70a_like`, `identity_user_session_key_hash_key`, `identity_user_session_user_id_48b38a12`)
- Изоляция: без `company_id`; RLS включена, FORCE; политики: `owner_all` (ALL), `user_company` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `identity_user_session_foreign_credentials_guard`, `user_session_key_not_ended`, `user_session_register_end`, `user_session_time_bound`

#### `importer_import_batch`

- Назначение: —
- Модель: `importer.ImportBatch`
- Связи: `company_id` → `core_company`, `confirmed_by_id` → `identity_user`, `created_by_id` → `identity_user`
- Ограничения: CHECK `CHECK ((errors_total >= 0))`; CHECK `CHECK ((rows_total >= 0))`; CHECK `CHECK (is_confidential)`
- Индексы: 5 (`import_batch_file_once`, `importer_import_batch_company_id_fd0a2c04`, `importer_import_batch_confirmed_by_id_9faca3f3`, `importer_import_batch_created_by_id_682fbf98`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `importer_import_key`

- Назначение: Ключи дубликатов строк подтверждённых пакетов: повторный импорт той же операции отвергается.
- Модель: `importer.ImportKey`
- Связи: `batch_id` → `importer_import_batch`, `company_id` → `core_company`
- Ограничения: CHECK `CHECK (is_confidential)`; UNIQUE `UNIQUE (company_id, key)`
- Индексы: 4 (`import_key_unique`, `importer_import_key_batch_id_d685e93a`, `importer_import_key_company_id_554070b5`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `ledger_account`

- Назначение: План счетов компании (канон `CLAUDE.md` §5, 1005…6090).
- Модель: `ledger.Account`
- Связи: `company_id` → `core_company`
- Ограничения: UNIQUE `UNIQUE (company_id, code)`
- Индексы: 3 (`ledger_account_code_unique`, `ledger_account_company_id_0dba66aa`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `ledger_account_guard`, `ledger_account_immutable`

#### `ledger_entry_line`

- Назначение: Строка проводки: счёт, дебет/кредит, валюта, сумма, сумма в TJS, курс, аналитики; неизменяема.
- Модель: `ledger.EntryLine`
- Связи: `account_id` → `ledger_account`, `company_id` → `core_company`, `entry_id` → `ledger_journal_entry`
- Ограничения: CHECK `CHECK (((amount > (0)::numeric) OR (amount_base > (0)::numeric)))`; CHECK `CHECK (((amount >= (0)::numeric) AND (amount_base >= (0)::numeric)))`; CHECK `CHECK ((fx_rate > (0)::numeric))`; CHECK `CHECK ((line_no >= 0))`; UNIQUE `UNIQUE (entry_id, line_no)`
- Индексы: 10 (`ledger_entr_company_2754b5_idx`, `ledger_entr_company_4ef0c9_idx`, `ledger_entr_company_85826e_idx`, `ledger_entr_company_8b0748_idx`, `ledger_entr_company_d2ba38_idx`, `ledger_entry_line_account_id_4f720efd`, `ledger_entry_line_company_id_32847494`, `ledger_entry_line_entry_id_0aa98421`, `ledger_line_no_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `ledger_entry_line_balance`, `ledger_entry_line_immutable`, `ledger_entry_line_seal`

#### `ledger_fiscal_period`

- Назначение: Строка появляется при первом закрытии. Отсутствие строки = период открыт.
- Модель: `ledger.FiscalPeriod`
- Связи: `closed_by_id` → `identity_user`, `company_id` → `core_company`, `reopened_by_id` → `identity_user`
- Ограничения: CHECK `CHECK ((end_date >= start_date))`
- Индексы: 6 (`ledger_fiscal_period_closed_by_id_d6cd9e94`, `ledger_fiscal_period_company_id_3ef37e01`, `ledger_fiscal_period_reopened_by_id_3bdbee3e`, `ledger_period_account_unique`, `ledger_period_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `ledger_fiscal_period_immutable`

#### `ledger_history_actual_balance`

- Назначение: Фактический остаток статьи на дату сверки истории (31.12.2026), введённый директором: касса, банк, подотчёт, дебиторка, кредиторка. Сам по себе учёт не меняет — расхождение закрывает только явная проводка HISTORY_RECONCILIATION, утверждённая директором (канон §9.3). Сумма — в естественном знаке счёта.
- Модель: `ledger.HistoryActualBalance`
- Связи: `company_id` → `core_company`, `entered_by_id` → `identity_user`
- Ограничения: UNIQUE `UNIQUE NULLS NOT DISTINCT (company_id, as_of, account_code, currency, money_account_id, counterparty_id, employee_id)`
- Индексы: 4 (`ledger_history_actual_balance_company_id_36922155`, `ledger_history_actual_balance_entered_by_id_13f918ef`, `ledger_history_actual_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `ledger_journal_entry`

- Назначение: Проводка главной книги: шапка, дата, `fact_date`, `operation_type`, идемпотентность; неизменяема.
- Модель: `ledger.JournalEntry`
- Связи: `approved_by_id` → `identity_user`, `company_id` → `core_company`, `created_by_id` → `identity_user`, `reversal_of_id` → `ledger_journal_entry`, `reversed_by_id` → `ledger_journal_entry`
- Ограничения: CHECK `CHECK ((fiscal_year >= 0))`; UNIQUE `UNIQUE (company_id, fiscal_year, number)`; UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 11 (`ledger_entry_idem_unique`, `ledger_entry_number_unique`, `ledger_jour_company_5d9d3c_idx`, `ledger_jour_company_6dfd01_idx`, `ledger_jour_company_c02d60_idx`, `ledger_journal_entry_approved_by_id_b8a81d6f`, `ledger_journal_entry_company_id_a5673dee`, `ledger_journal_entry_created_by_id_9632419f`, `ledger_journal_entry_reversal_of_id_b57a8dff`, `ledger_journal_entry_reversed_by_id_03265b43`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `ledger_journal_entry_balance`, `ledger_journal_entry_guard`, `ledger_journal_entry_immutable`

#### `ledger_opening_source`

- Назначение: Единственный источник остатков на 01.01.2027 (канон §9.3): одна строка на компанию.
- Модель: `ledger.OpeningSource`
- Связи: `company_id` → `core_company`, `provisional_entry_id` → `ledger_journal_entry`, `switched_by_id` → `identity_user`
- Ограничения: UNIQUE `UNIQUE (company_id)`
- Индексы: 5 (`ledger_opening_source_company_id_d01febfa`, `ledger_opening_source_provisional_entry_id_d64fde7d`, `ledger_opening_source_single`, `ledger_opening_source_switched_by_id_20376ce7`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `ledger_opening_source_immutable`

#### `loans_loan`

- Назначение: Денежный заём (полученный): стороны, валюта, сумма, проценты; проводки — через ledger.
- Модель: `loans.Loan`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`
- Ограничения: CHECK `CHECK ((drawn_total <= principal))`; CHECK `CHECK ((interest_paid <= interest_accrued))`; CHECK `CHECK ((principal > (0)::numeric))`; CHECK `CHECK ((principal_repaid <= drawn_total))`; UNIQUE `UNIQUE (company_id, number)`
- Индексы: 5 (`loan_idem_unique`, `loan_number_unique`, `loans_loan_company_id_75c14233`, `loans_loan_created_by_id_cbe2b2ae`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `loans_operation`

- Назначение: Фактическая операция по займу. Неизменяема (триггер БД).
- Модель: `loans.LoanOperation`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`, `entry_id` → `ledger_journal_entry`, `loan_id` → `loans_loan`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, batch_key, kind)`
- Индексы: 7 (`loan_accrual_date_unique`, `loan_operation_idem_unique`, `loans_operation_company_id_d6c5d6b9`, `loans_operation_created_by_id_50da04ee`, `loans_operation_entry_id_cc8c2e65`, `loans_operation_loan_id_b407bb18`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `loans_operation_immutable`

#### `loans_schedule_line`

- Назначение: Плановый платёж по договору займа (для платёжного календаря и просрочки).
- Модель: `loans.LoanScheduleLine`
- Связи: `company_id` → `core_company`, `loan_id` → `loans_loan`
- Индексы: 3 (`loans_schedule_line_company_id_06d7d3cd`, `loans_schedule_line_loan_id_f115f7cd`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `notifications_notification`

- Назначение: Внутреннее уведомление. Текст не хранится: клиент собирает его из `kind` и `params` на языке пользователя. В `params` нет сумм, остатков и названий счетов — только номера объектов и коды причин.
- Модель: `notifications.Notification`
- Связи: `company_id` → `core_company`, `recipient_id` → `identity_user`
- Ограничения: CHECK `CHECK (((severity)::text = ANY ((ARRAY['INFO'::character varying, 'WARNING'::character varying, 'CRITICAL'::character varying])::text[])))`
- Индексы: 5 (`notif_dedup_per_recipient`, `notif_recipient_unread`, `notifications_notification_company_id_b6cbe5b5`, `notifications_notification_recipient_id_d055f3f0`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `recipient_only_delete` (DELETE), `recipient_only_select` (SELECT), `recipient_only_update` (UPDATE)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE
- Триггеры: `notifications_notification_guard`

#### `payroll_accrual_reversal`

- Назначение: Отмена начисления ведомости по утверждённой корректировке: сторно начисления, премий, удержаний и зачёта авансов одной транзакцией; ведомость возвращается в черновик.
- Модель: `payroll.PayrollAccrualReversal`
- Связи: `company_id` → `core_company`, `reversed_by_id` → `identity_user`, `sheet_id` → `payroll_sheet`
- Ограничения: CHECK `CHECK ((accrual_round >= 0))`; UNIQUE `UNIQUE (sheet_id, accrual_round)`
- Индексы: 5 (`payroll_accrual_reversal_company_id_5e5d8443`, `payroll_accrual_reversal_reversed_by_id_c69d3af8`, `payroll_accrual_reversal_round_unique`, `payroll_accrual_reversal_sheet_id_bfba5f35`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `payroll_accrual_reversal_immutable`

#### `payroll_advance`

- Назначение: Аванс по зарплате до начисления: Дт 1220 / Кт деньги. Не расход.
- Модель: `payroll.PayrollAdvance`
- Связи: `company_id` → `core_company`, `employee_id` → `payroll_employee`, `entry_id` → `ledger_journal_entry`, `paid_by_id` → `identity_user`
- Ограничения: CHECK `CHECK (((amount > (0)::numeric) AND (offset_total >= (0)::numeric) AND (offset_total <= amount)))`; UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 6 (`payroll_advance_company_id_8e8edd0e`, `payroll_advance_employee_id_cf46dca9`, `payroll_advance_entry_id_e739dd21`, `payroll_advance_idem_unique`, `payroll_advance_paid_by_id_f9e7c333`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `payroll_advance_immutable`

#### `payroll_employee`

- Назначение: Сотрудник для расчёта зарплаты: схема оплаты `pay_scheme`, ставки, конфиденциальность.
- Модель: `payroll.Employee`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`, `user_id` → `identity_user`
- Ограничения: UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 6 (`payroll_employee_company_id_6859da56`, `payroll_employee_created_by_id_670735b4`, `payroll_employee_idem_unique`, `payroll_employee_user_id_ea80fd24`, `payroll_employee_user_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `payroll_employee_rate`

- Назначение: Ставка с даты: оклад в месяц (FIXED_MONTHLY) или ставка за день (DAILY_RATE). История неизменяема.
- Модель: `payroll.EmployeeRate`
- Связи: `company_id` → `core_company`, `employee_id` → `payroll_employee`, `set_by_id` → `identity_user`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, employee_id, valid_from)`
- Индексы: 5 (`payroll_employee_rate_company_id_88cee9dc`, `payroll_employee_rate_employee_id_4eedcda6`, `payroll_employee_rate_set_by_id_6ddaeae9`, `payroll_rate_date_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `payroll_employee_rate_immutable`

#### `payroll_payout`

- Назначение: Выплата по строке ведомости (в т. ч. частичная): Дт 2030 / Кт деньги. Неизменяема.
- Модель: `payroll.PayrollPayout`
- Связи: `company_id` → `core_company`, `employee_id` → `payroll_employee`, `entry_id` → `ledger_journal_entry`, `line_id` → `payroll_sheet_line`, `paid_by_id` → `identity_user`, `sheet_id` → `payroll_sheet`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, batch_key, line_id)`
- Индексы: 8 (`payroll_payout_company_id_4179ed23`, `payroll_payout_employee_id_1121d43a`, `payroll_payout_entry_id_f546397d`, `payroll_payout_idem_unique`, `payroll_payout_line_id_e13e2e13`, `payroll_payout_paid_by_id_0bd21af6`, `payroll_payout_sheet_id_150192c6`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `payroll_payout_immutable`

#### `payroll_payout_reversal`

- Назначение: Сторно выплаты по утверждённой корректировке. Сама выплата неизменяема; строка фиксирует её отмену.
- Модель: `payroll.PayrollPayoutReversal`
- Связи: `company_id` → `core_company`, `payout_id` → `payroll_payout`, `reversal_entry_id` → `ledger_journal_entry`, `reversed_by_id` → `identity_user`
- Ограничения: UNIQUE `UNIQUE (payout_id)`
- Индексы: 5 (`payroll_payout_reversal_company_id_77585186`, `payroll_payout_reversal_payout_id_key`, `payroll_payout_reversal_reversal_entry_id_8b2e20d6`, `payroll_payout_reversal_reversed_by_id_5d24500b`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `payroll_payout_reversal_immutable`

#### `payroll_settings`

- Назначение: Настройки зарплаты компании. Меняет только CEO (и в БД), изменение — в журнале аудита. `withholding_limit_percent` — законодательный предел удержания из зарплаты, % от начисленного за месяц. Значение вводит CEO после юридической проверки норм РТ; пока не задано, удержание недоступно (№84).
- Модель: `payroll.PayrollSettings`
- Связи: `company_id` → `core_company`, `updated_by_id` → `identity_user`
- Ограничения: CHECK `CHECK (((withholding_limit_percent IS NULL) OR ((withholding_limit_percent > (0)::numeric) AND (withholding_limit_percent <= (100)::numeric)`; UNIQUE `UNIQUE (company_id)`
- Индексы: 4 (`payroll_settings_company_id_7eb68116`, `payroll_settings_one_per_company`, `payroll_settings_updated_by_id_9851acc3`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `ceo_write_delete` (DELETE), `ceo_write_insert` (INSERT), `ceo_write_update` (UPDATE), `company_isolation` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `payroll_sheet`

- Назначение: Зарплатная ведомость (предварительная и окончательная, решение №83).
- Модель: `payroll.PayrollSheet`
- Связи: `accrual_entry_id` → `ledger_journal_entry`, `approved_by_id` → `identity_user`, `bonus_entry_id` → `ledger_journal_entry`, `company_id` → `core_company`, `created_by_id` → `identity_user`, `deduction_entry_id` → `ledger_journal_entry`, `offset_entry_id` → `ledger_journal_entry`
- Ограничения: CHECK `CHECK ((accrual_round >= 0))`; UNIQUE `UNIQUE (company_id, idempotency_key)`; UNIQUE `UNIQUE (company_id, number)`
- Индексы: 10 (`payroll_sheet_accrual_entry_id_13c595b6`, `payroll_sheet_approved_by_id_b968d9b0`, `payroll_sheet_bonus_entry_id_48e4bb1d`, `payroll_sheet_company_id_736188e5`, `payroll_sheet_created_by_id_da457fbb`, `payroll_sheet_deduction_entry_id_7ffbe00b`, `payroll_sheet_idem_unique`, `payroll_sheet_number_unique`, `payroll_sheet_offset_entry_id_8947a5e7`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `payroll_sheet_event`

- Назначение: История изменений и утверждений ведомости (№83). Видна тем же ролям, что и ведомость; неизменяема.
- Модель: `payroll.PayrollSheetEvent`
- Связи: `actor_id` → `identity_user`, `company_id` → `core_company`, `sheet_id` → `payroll_sheet`
- Индексы: 4 (`payroll_sheet_event_actor_id_a00e638e`, `payroll_sheet_event_company_id_8a77029d`, `payroll_sheet_event_sheet_id_b47be346`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `payroll_sheet_event_immutable`

#### `payroll_sheet_line`

- Назначение: Строка ведомости: начислено, авансы, удержания, к выплате.
- Модель: `payroll.PayrollLine`
- Связи: `company_id` → `core_company`, `employee_id` → `payroll_employee`, `sheet_id` → `payroll_sheet`
- Ограничения: CHECK `CHECK (((accrued >= (0)::numeric) AND (advance_offset >= (0)::numeric) AND (bonus >= (0)::numeric) AND (deduction >= (0)::numeric) AND (paid`; CHECK `CHECK ((accrued >= ((((deduction + advance_offset) + withheld) + paid) - bonus)))`; UNIQUE `UNIQUE (company_id, employee_id, period)`
- Индексы: 5 (`payroll_line_period_unique`, `payroll_sheet_line_company_id_70db4367`, `payroll_sheet_line_employee_id_a2338fb1`, `payroll_sheet_line_sheet_id_deeef309`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `payroll_sheet_line_project`

- Назначение: Распределение начисления производственного сотрудника по объектам (по табелю).
- Модель: `payroll.PayrollLineProject`
- Связи: `company_id` → `core_company`, `line_id` → `payroll_sheet_line`, `project_id` → `projects_project`
- Ограничения: UNIQUE `UNIQUE (line_id, project_id)`
- Индексы: 5 (`payroll_line_project_unique`, `payroll_sheet_line_project_company_id_90d24931`, `payroll_sheet_line_project_line_id_d1ad664e`, `payroll_sheet_line_project_project_id_abacde67`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `payroll_timesheet`

- Назначение: Табель за период (`DRAFT`→`SUBMITTED`→`ACCEPTED`/`RETURNED`).
- Модель: `payroll.Timesheet`
- Связи: `accepted_by_id` → `identity_user`, `company_id` → `core_company`, `created_by_id` → `identity_user`, `sheet_id` → `payroll_sheet`
- Ограничения: UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 6 (`payroll_timesheet_accepted_by_id_99e243cb`, `payroll_timesheet_company_id_138b6a4b`, `payroll_timesheet_created_by_id_7984937e`, `payroll_timesheet_sheet_id_cb38e9c6`, `payroll_ts_idem_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `payroll_timesheet_import`

- Назначение: Импорт табеля из Excel: один файл (по содержимому) — один табель; повторная загрузка не создаёт дубль.
- Модель: `payroll.TimesheetImport`
- Связи: `company_id` → `core_company`, `imported_by_id` → `identity_user`, `timesheet_id` → `payroll_timesheet`
- Ограничения: CHECK `CHECK ((rows >= 0))`; UNIQUE `UNIQUE (company_id, file_sha256)`
- Индексы: 5 (`payroll_timesheet_import_company_id_3a9ccd91`, `payroll_timesheet_import_imported_by_id_18f4a84f`, `payroll_timesheet_import_timesheet_id_d2a0dd5f`, `payroll_ts_import_file_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `payroll_timesheet_line`

- Назначение: Строка табеля: сотрудник, день/объём, проект.
- Модель: `payroll.TimesheetLine`
- Связи: `company_id` → `core_company`, `employee_id` → `payroll_employee`, `project_id` → `projects_project`, `timesheet_id` → `payroll_timesheet`
- Ограничения: CHECK `CHECK (((days > (0)::numeric) AND (days <= (1)::numeric)))`; UNIQUE `UNIQUE (timesheet_id, employee_id, work_date, project_id)`
- Индексы: 6 (`payroll_timesheet_line_company_id_f1b0244a`, `payroll_timesheet_line_employee_id_f8cf3f8f`, `payroll_timesheet_line_project_id_94c47b6c`, `payroll_timesheet_line_timesheet_id_465782b7`, `payroll_ts_line_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `payroll_withholding`

- Назначение: Удержание долга по подотчёту из зарплаты (№84): только индивидуальным решением CEO, с основанием и документом. Одна проводка Дт 2030 / Кт 1100 гасит и задолженность по зарплате, и долг по подотчёту.
- Модель: `payroll.PayrollWithholding`
- Связи: `company_id` → `core_company`, `decided_by_id` → `identity_user`, `employee_id` → `payroll_employee`, `entry_id` → `ledger_journal_entry`, `line_id` → `payroll_sheet_line`, `payment_request_id` → `requests_payment_request`, `requested_by_id` → `identity_user`, `reversal_entry_id` → `ledger_journal_entry`, `sheet_id` → `payroll_sheet`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 11 (`payroll_withholding_company_id_e845f787`, `payroll_withholding_decided_by_id_7c49edd2`, `payroll_withholding_employee_id_aad52d53`, `payroll_withholding_entry_id_1629e93b`, `payroll_withholding_idem_unique`, `payroll_withholding_line_id_9ab82b04`, `payroll_withholding_payment_request_id_e38f155f`, `payroll_withholding_requested_by_id_3ca79906`, `payroll_withholding_reversal_entry_id_516415a1`, `payroll_withholding_sheet_id_59085bed`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL), `payroll_roles` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `payroll_withholding_immutable`

#### `projects_budget`

- Назначение: Версия бюджета проекта в базовой валюте (TJS). Действует ровно одна версия APPROVED.
- Модель: `projects.Budget`
- Связи: `approved_by_id` → `identity_user`, `company_id` → `core_company`, `project_id` → `projects_project`
- Ограничения: CHECK `CHECK (((warn_threshold_pct >= 1) AND (warn_threshold_pct <= 100)))`; CHECK `CHECK ((version >= 0))`; CHECK `CHECK ((warn_threshold_pct >= 0))`; UNIQUE `UNIQUE (company_id, project_id, version)`
- Индексы: 7 (`budget_idem_unique`, `budget_one_approved_per_project`, `budget_version_unique`, `projects_budget_approved_by_id_2db1f334`, `projects_budget_company_id_cc12355a`, `projects_budget_project_id_22b89460`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `projects_budget_line`

- Назначение: Строка бюджета проекта по статье `budget_item`.
- Модель: `projects.BudgetLine`
- Связи: `budget_id` → `projects_budget`, `company_id` → `core_company`
- Ограничения: CHECK `CHECK ((amount >= (0)::numeric))`; UNIQUE `UNIQUE (budget_id, budget_item)`
- Индексы: 4 (`budget_line_item_unique`, `projects_budget_line_budget_id_b0e255ec`, `projects_budget_line_company_id_b8479142`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `projects_budget_overrun_approval`

- Назначение: Разрешение CEO на превышение бюджета. Неизменяемо (триггер БД).
- Модель: `projects.BudgetOverrunApproval`
- Связи: `approved_by_id` → `identity_user`, `company_id` → `core_company`, `project_id` → `projects_project`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`
- Индексы: 5 (`overrun_idem_unique`, `projects_budget_overrun_approval_approved_by_id_317caf4b`, `projects_budget_overrun_approval_company_id_5325acfc`, `projects_budget_overrun_approval_project_id_f825d9e6`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `projects_budget_overrun_approval_immutable`

#### `projects_contract`

- Назначение: Договор с заказчиком по проекту.
- Модель: `projects.Contract`
- Связи: `company_id` → `core_company`, `currency_id` → `core_currency`, `project_id` → `projects_project`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, project_id, number)`
- Индексы: 7 (`contract_idem_unique`, `contract_number_unique`, `projects_contract_company_id_817f110e`, `projects_contract_currency_id_db7de0e3`, `projects_contract_currency_id_db7de0e3_like`, `projects_contract_project_id_276bffe6`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `projects_contract_amendment`

- Назначение: Допсоглашение: исходный договор не правится, действующая сумма = последняя new_amount.
- Модель: `projects.ContractAmendment`
- Связи: `company_id` → `core_company`, `contract_id` → `projects_contract`, `created_by_id` → `identity_user`
- Ограничения: CHECK `CHECK ((new_amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, contract_id, number)`
- Индексы: 6 (`amendment_idem_unique`, `amendment_number_unique`, `projects_contract_amendment_company_id_dd16bd40`, `projects_contract_amendment_contract_id_0e3e3078`, `projects_contract_amendment_created_by_id_dbb65feb`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `projects_contract_stage`

- Назначение: Этап договора (сумма, срок; приёмка — `receivables_work_acceptance`).
- Модель: `projects.ContractStage`
- Связи: `company_id` → `core_company`, `contract_id` → `projects_contract`
- Ограничения: CHECK `CHECK (("position" >= 0))`; CHECK `CHECK ((amount > (0)::numeric))`; CHECK `CHECK ((due_days >= 0))`
- Индексы: 4 (`projects_contract_stage_company_id_376ecdde`, `projects_contract_stage_contract_id_956bca59`, `stage_idem_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `projects_project`

- Назначение: Проект. Создаёт и видит только CEO; остальным ролям доступен краткий список (id, название).
- Модель: `projects.Project`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`, `customer_id` → `counterparties_customer`
- Ограничения: UNIQUE `UNIQUE (company_id, code)`
- Индексы: 6 (`project_code_unique`, `project_idem_unique`, `projects_project_company_id_66b5c58b`, `projects_project_created_by_id_c49d7b6d`, `projects_project_customer_id_731c79d1`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `receivables_customer_receipt`

- Назначение: Поступление: часть гасит дебиторку (Кт 1200), остальное — аванс (Кт 2020). Наличные — только на 1005.
- Модель: `receivables.CustomerReceipt`
- Связи: `advance_entry_id` → `ledger_journal_entry`, `company_id` → `core_company`, `contract_id` → `projects_contract`, `created_by_id` → `identity_user`, `customer_id` → `counterparties_customer`, `payment_entry_id` → `ledger_journal_entry`, `project_id` → `projects_project`, `stage_id` → `projects_contract_stage`
- Ограничения: CHECK `CHECK ((amount = (receivable_part + advance_part)))`; CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, idempotency_key)`; UNIQUE `UNIQUE (company_id, number)`
- Индексы: 11 (`receipt_idem_unique`, `receipt_number_unique`, `receivables_customer_receipt_advance_entry_id_e1acdf20`, `receivables_customer_receipt_company_id_e96470e8`, `receivables_customer_receipt_contract_id_70dd5b69`, `receivables_customer_receipt_created_by_id_01449b63`, `receivables_customer_receipt_customer_id_09332c13`, `receivables_customer_receipt_payment_entry_id_76e73a1e`, `receivables_customer_receipt_project_id_dbdaaf87`, `receivables_customer_receipt_stage_id_13ef61f5`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `receivables_customer_receipt_immutable`

#### `receivables_customer_refund`

- Назначение: Возврат аванса заказчику: Дт 2020 / Кт деньги, в пределах сальдо аванса по договору.
- Модель: `receivables.CustomerRefund`
- Связи: `company_id` → `core_company`, `contract_id` → `projects_contract`, `created_by_id` → `identity_user`, `customer_id` → `counterparties_customer`, `entry_id` → `ledger_journal_entry`, `project_id` → `projects_project`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 8 (`customer_refund_idem_unique`, `receivables_customer_refund_company_id_cdffb42d`, `receivables_customer_refund_contract_id_b690b631`, `receivables_customer_refund_created_by_id_9c6b0e09`, `receivables_customer_refund_customer_id_34455c17`, `receivables_customer_refund_entry_id_8a65edd6`, `receivables_customer_refund_project_id_84fc0793`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `receivables_customer_refund_immutable`

#### `receivables_receipt_allocation`

- Назначение: Распределение поступления по договорам — решение CEO (№82): долг, аванс или частично; без автоматики. Сумма распределений = сумме поступления. Позиция договора считается по распределениям.
- Модель: `receivables.ReceiptAllocation`
- Связи: `company_id` → `core_company`, `contract_id` → `projects_contract`, `project_id` → `projects_project`, `receipt_id` → `receivables_customer_receipt`, `work_acceptance_id` → `receivables_work_acceptance`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`
- Индексы: 6 (`receivables_receipt_allocation_company_id_fb2e4109`, `receivables_receipt_allocation_contract_id_048d2833`, `receivables_receipt_allocation_project_id_25cd5f50`, `receivables_receipt_allocation_receipt_id_4ce48acb`, `receivables_receipt_allocation_work_acceptance_id_7c2b9673`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `receivables_receipt_allocation_immutable`

#### `receivables_work_acceptance`

- Назначение: Приёмка работ — единственный источник выручки 4010 (решение №3). Регистрирует директор.
- Модель: `receivables.WorkAcceptance`
- Связи: `company_id` → `core_company`, `contract_id` → `projects_contract`, `created_by_id` → `identity_user`, `customer_id` → `counterparties_customer`, `entry_id` → `ledger_journal_entry`, `offset_entry_id` → `ledger_journal_entry`, `project_id` → `projects_project`, `stage_id` → `projects_contract_stage`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; CHECK `CHECK ((offset_amount <= amount))`; UNIQUE `UNIQUE (company_id, idempotency_key)`; UNIQUE `UNIQUE (company_id, number)`
- Индексы: 11 (`acceptance_idem_unique`, `acceptance_number_unique`, `receivables_work_acceptance_company_id_d118ae33`, `receivables_work_acceptance_contract_id_62f82623`, `receivables_work_acceptance_created_by_id_2004fbde`, `receivables_work_acceptance_customer_id_ad8b6c57`, `receivables_work_acceptance_entry_id_4139e2e5`, `receivables_work_acceptance_offset_entry_id_2fc2ebba`, `receivables_work_acceptance_project_id_2a5b82fa`, `receivables_work_acceptance_stage_id_7a6d2ca5`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `receivables_work_acceptance_immutable`

#### `recurring_occurrence`

- Назначение: Одна заявка на график и период: уникальность — защита от повторного формирования (T-35, T-44).
- Модель: `recurring.RecurringOccurrence`
- Связи: `company_id` → `core_company`, `payment_request_id` → `requests_payment_request`, `schedule_id` → `recurring_schedule`
- Ограничения: UNIQUE `UNIQUE (payment_request_id)`; UNIQUE `UNIQUE (schedule_id, period_start)`
- Индексы: 5 (`recurring_occurrence_company_id_24e94f92`, `recurring_occurrence_payment_request_id_key`, `recurring_occurrence_period_unique`, `recurring_occurrence_schedule_id_fc294dca`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `recurring_ceo_or_responsible` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `recurring_schedule`

- Назначение: График регулярных платежей (`DRAFT`, `APPROVED`, `SUSPENDED`, `EXPIRED`).
- Модель: `recurring.RecurringSchedule`
- Связи: `approved_by_id` → `identity_user`, `company_id` → `core_company`, `created_by_id` → `identity_user`, `expense_category_id` → `expenses_category`, `project_id` → `projects_project`, `responsible_id` → `identity_user`, `supplier_id` → `counterparties_supplier`
- Ограничения: CHECK `CHECK (((pay_day >= 1) AND (pay_day <= 31)))`; CHECK `CHECK ((amount > (0)::numeric))`; CHECK `CHECK ((approved_limit >= amount))`; CHECK `CHECK ((pay_day >= 0))`; UNIQUE `UNIQUE (company_id, number)`
- Индексы: 10 (`recurring_schedule_approved_by_id_2ec6fd6c`, `recurring_schedule_company_id_88ef6a3a`, `recurring_schedule_created_by_id_ae982766`, `recurring_schedule_expense_category_id_128e3cba`, `recurring_schedule_idem_unique`, `recurring_schedule_number_unique`, `recurring_schedule_project_id_7d723bd0`, `recurring_schedule_responsible_id_bc962184`, `recurring_schedule_supplier_id_1307ebed`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `recurring_ceo_or_responsible` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `requests_approval_event`

- Назначение: История согласования. Неизменяема (триггер БД).
- Модель: `requests.ApprovalEvent`
- Связи: `actor_id` → `identity_user`, `company_id` → `core_company`, `request_id` → `requests_payment_request`
- Индексы: 4 (`requests_approval_event_actor_id_0ca63de7`, `requests_approval_event_company_id_15eeddb9`, `requests_approval_event_request_id_32c12e92`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `requests_approval_event_immutable`

#### `requests_document`

- Назначение: Реквизиты подтверждающего документа. Файл хранит модуль documents (ссылка document_id).
- Модель: `requests.RequestDocument`
- Связи: `company_id` → `core_company`, `registered_by_id` → `identity_user`, `supplier_id` → `counterparties_supplier`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`
- Индексы: 4 (`requests_document_company_id_df30aef5`, `requests_document_registered_by_id_c711eb23`, `requests_document_supplier_id_13269b1e`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `requests_document_allocation`

- Назначение: Распределение суммы документа на заявку. Сумма распределений документа ≤ суммы документа.
- Модель: `requests.DocumentAllocation`
- Связи: `company_id` → `core_company`, `document_id` → `requests_document`, `registered_by_id` → `identity_user`, `request_id` → `requests_payment_request`, `verified_by_id` → `identity_user`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, idempotency_key)`; UNIQUE `UNIQUE (document_id, request_id)`
- Индексы: 8 (`request_allocation_document_unique`, `request_allocation_idem_unique`, `requests_document_allocation_company_id_4dcaaa1e`, `requests_document_allocation_document_id_952579ab`, `requests_document_allocation_registered_by_id_6c1a1f0c`, `requests_document_allocation_request_id_0a9025e0`, `requests_document_allocation_verified_by_id_0647b7bb`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `requests_expense_recognition`

- Назначение: Признание расхода по проверенному документу: Дт расход / Кт 2010. Одно на распределение. Неизменяемо.
- Модель: `requests.ExpenseRecognition`
- Связи: `allocation_id` → `requests_document_allocation`, `company_id` → `core_company`, `entry_id` → `ledger_journal_entry`, `recognized_by_id` → `identity_user`, `request_id` → `requests_payment_request`
- Ограничения: UNIQUE `UNIQUE (allocation_id)`
- Индексы: 6 (`requests_expense_recognition_allocation_id_key`, `requests_expense_recognition_company_id_9a11a5fc`, `requests_expense_recognition_entry_id_da23fb46`, `requests_expense_recognition_recognized_by_id_ee0d6308`, `requests_expense_recognition_request_id_895e833b`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `requests_expense_recognition_immutable`

#### `requests_operation_reversal`

- Назначение: Сторно операции заявки по утверждённой директором корректировке. Исходные строки (оплата, возврат, признание) неизменяемы; сторнированной считается операция, на которую есть запись здесь. Неизменяема.
- Модель: `requests.OperationReversal`
- Связи: `company_id` → `core_company`, `original_entry_id` → `ledger_journal_entry`, `payment_id` → `requests_payment`, `recognition_id` → `requests_expense_recognition`, `refund_id` → `requests_supplier_refund`, `request_id` → `requests_payment_request`, `reversal_entry_id` → `ledger_journal_entry`, `reversed_by_id` → `identity_user`, `unoffset_entry_id` → `ledger_journal_entry`
- Ограничения: CHECK `CHECK (((((kind)::text = 'PAYMENT'::text) AND (payment_id IS NOT NULL) AND (recognition_id IS NULL) AND (refund_id IS NULL)) OR (((kind)::te`; CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (original_entry_id)`; UNIQUE `UNIQUE (payment_id)`; UNIQUE `UNIQUE (recognition_id)`; UNIQUE `UNIQUE (refund_id)`
- Индексы: 10 (`requests_operation_reversal_company_id_9c9dfd9f`, `requests_operation_reversal_original_entry_id_key`, `requests_operation_reversal_payment_id_key`, `requests_operation_reversal_recognition_id_key`, `requests_operation_reversal_refund_id_key`, `requests_operation_reversal_request_id_2cb84263`, `requests_operation_reversal_reversal_entry_id_771d2ae3`, `requests_operation_reversal_reversed_by_id_a16fdfb7`, `requests_operation_reversal_unoffset_entry_id_c38f1d3b`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `requests_operation_reversal_immutable`

#### `requests_payment`

- Назначение: Оплата по заявке: Дт 1210 / Кт денежный счёт. Расход не признаёт (решение №37). Неизменяема.
- Модель: `requests.Payment`
- Связи: `company_id` → `core_company`, `entry_id` → `ledger_journal_entry`, `paid_by_id` → `identity_user`, `request_id` → `requests_payment_request`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 6 (`payment_idem_unique`, `requests_payment_company_id_a5c62f82`, `requests_payment_entry_id_72d30b17`, `requests_payment_paid_by_id_5ba4dd68`, `requests_payment_request_id_5b6596cb`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `requests_payment_immutable`

#### `requests_payment_request`

- Назначение: Финансовая заявка: три оси статусов, суммы, закрытие.
- Модель: `requests.PaymentRequest`
- Связи: `additional_requested_by_id` → `identity_user`, `approved_by_id` → `identity_user`, `closed_by_id` → `identity_user`, `company_id` → `core_company`, `expense_category_id` → `expenses_category`, `initiator_id` → `identity_user`, `project_id` → `projects_project`, `responsible_id` → `identity_user`, `supplier_id` → `counterparties_supplier`, `verification_requested_by_id` → `identity_user`
- Ограничения: CHECK `CHECK (((offset_total >= (0)::numeric) AND (offset_total <= recognized_total) AND (paid_total >= (0)::numeric) AND (recognized_total >= (0):`; CHECK `CHECK ((requested_amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, number)`
- Индексы: 15 (`payment_request_idem_unique`, `payment_request_number_unique`, `requests_pa_company_10ebc5_idx`, `requests_pa_company_6dde77_idx`, `requests_payment_request_additional_requested_by_id_434d6db5`, `requests_payment_request_approved_by_id_4690461a`, `requests_payment_request_closed_by_id_f81b72c7`, `requests_payment_request_company_id_25c52717`, `requests_payment_request_expense_category_id_5d2e3b1d`, `requests_payment_request_initiator_id_56ae0865`, `requests_payment_request_project_id_0d77ff6b`, `requests_payment_request_responsible_id_ddb034b0` …)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `requests_payment_request_item`

- Назначение: Позиция заявки (товар/услуга, количество, цена).
- Модель: `requests.PaymentRequestItem`
- Связи: `company_id` → `core_company`, `request_id` → `requests_payment_request`
- Ограничения: CHECK `CHECK (("position" >= 0))`
- Индексы: 3 (`requests_payment_request_item_company_id_4005d3b5`, `requests_payment_request_item_request_id_f1de7c9f`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE, DELETE

#### `requests_supplier_offset`

- Назначение: Автозачёт Дт 2010 / Кт 1210 в пределах заявки. Неизменяем.
- Модель: `requests.SupplierOffset`
- Связи: `company_id` → `core_company`, `entry_id` → `ledger_journal_entry`, `request_id` → `requests_payment_request`
- Ограничения: CHECK `CHECK ((seq >= 0))`; UNIQUE `UNIQUE (request_id, seq)`
- Индексы: 5 (`requests_supplier_offset_company_id_3399c23b`, `requests_supplier_offset_entry_id_7f2e0d8d`, `requests_supplier_offset_request_id_6340ea91`, `supplier_offset_seq_unique`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `requests_supplier_offset_immutable`

#### `requests_supplier_refund`

- Назначение: Возврат денег поставщиком: Дт деньги (или 1100) / Кт 1210. Неизменяем.
- Модель: `requests.SupplierRefund`
- Связи: `company_id` → `core_company`, `entry_id` → `ledger_journal_entry`, `received_by_id` → `identity_user`, `request_id` → `requests_payment_request`
- Ограничения: CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 6 (`refund_idem_unique`, `requests_supplier_refund_company_id_10a6e1e1`, `requests_supplier_refund_entry_id_707dc1c7`, `requests_supplier_refund_received_by_id_dc5f5960`, `requests_supplier_refund_request_id_3da5b059`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `requests_supplier_refund_immutable`

#### `treasury_cash_reconciliation`

- Назначение: Сверка кассы: расчётный и фактический остаток, расхождение (без автоисправления).
- Модель: `treasury.CashReconciliation`
- Связи: `company_id` → `core_company`, `confirmed_by_id` → `identity_user`, `money_account_id` → `treasury_money_account`
- Ограничения: UNIQUE `UNIQUE (company_id, idempotency_key)`; UNIQUE `UNIQUE (money_account_id, day)`
- Индексы: 6 (`cash_reconciliation_idem_unique`, `cash_reconciliation_one_per_day`, `treasury_cash_reconciliation_company_id_02543c80`, `treasury_cash_reconciliation_confirmed_by_id_8cd406f4`, `treasury_cash_reconciliation_money_account_id_e7b4d74b`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `treasury_cash_reconciliation_immutable`

#### `treasury_fx_exchange`

- Назначение: Обмен валют: две ноги, фактический курс, курсовая разница.
- Модель: `treasury.FxExchange`
- Связи: `company_id` → `core_company`, `entry_id` → `ledger_journal_entry`, `fee_entry_id` → `ledger_journal_entry`, `from_account_id` → `treasury_money_account`, `responsible_id` → `identity_user`, `to_account_id` → `treasury_money_account`
- Ограничения: CHECK `CHECK (((amount_from > (0)::numeric) AND (amount_to > (0)::numeric) AND (fee >= (0)::numeric)))`; UNIQUE `UNIQUE (company_id, idempotency_key)`
- Индексы: 8 (`fx_exchange_idem_unique`, `treasury_fx_exchange_company_id_2b658819`, `treasury_fx_exchange_entry_id_9ad8dd09`, `treasury_fx_exchange_fee_entry_id_fd844cdd`, `treasury_fx_exchange_from_account_id_b5b33ef8`, `treasury_fx_exchange_responsible_id_be227e02`, `treasury_fx_exchange_to_account_id_1cd84569`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `treasury_fx_exchange_immutable`

#### `treasury_fx_revaluation`

- Назначение: Переоценка валютных статей на дату (4031/6051). Запись неизменяема; виден только директору.
- Модель: `treasury.FxRevaluation`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`
- Ограничения: CHECK `CHECK (((gain_total >= (0)::numeric) AND (loss_total >= (0)::numeric) AND (rate > (0)::numeric)))`; UNIQUE `UNIQUE (company_id, idempotency_key, currency)`
- Индексы: 5 (`fx_reval_idem_unique`, `treasury_fx_company_a63afb_idx`, `treasury_fx_revaluation_company_id_8dad8920`, `treasury_fx_revaluation_created_by_id_2a69fb52`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `treasury_fx_revaluation_immutable`

#### `treasury_money_account`

- Назначение: Денежный счёт (`kind`: CEO_ON_HAND, HOME_CASH, OFFICE_CASH, BANK, TRANSIT, ACCOUNTABLE).
- Модель: `treasury.MoneyAccount`
- Связи: `company_id` → `core_company`, `responsible_user_id` → `identity_user`
- Ограничения: CHECK `CHECK (((((kind)::text = ANY ((ARRAY['CEO_ON_HAND'::character varying, 'HOME_CASH'::character varying])::text[])) AND is_confidential) OR ((`; CHECK `CHECK (((NOT ((kind)::text = 'ACCOUNTABLE'::text)) OR (employee_id IS NOT NULL)))`
- Индексы: 6 (`money_account_accountable_unique`, `money_account_ceo_on_hand_unique`, `money_account_transit_unique`, `treasury_money_account_company_id_652e3798`, `treasury_money_account_responsible_user_id_35b2801e`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `treasury_money_account_immutable`

#### `treasury_money_account_balance`

- Назначение: Кэш остатка. Изменяется только хуком проводки под блокировкой счёта.
- Модель: `treasury.MoneyAccountBalance`
- Связи: `company_id` → `core_company`, `money_account_id` → `treasury_money_account`, `updated_entry_id` → `ledger_journal_entry`
- Ограничения: CHECK `CHECK ((balance >= (0)::numeric))`; UNIQUE `UNIQUE (money_account_id)`
- Индексы: 4 (`treasury_money_account_balance_company_id_ac91d119`, `treasury_money_account_balance_money_account_id_key`, `treasury_money_account_balance_updated_entry_id_a6146ba0`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `treasury_money_account_balance_immutable`

#### `treasury_reconciliation_note`

- Назначение: Объяснение расхождения сверки. Сама сверка неизменяема, объяснения только добавляются.
- Модель: `treasury.ReconciliationNote`
- Связи: `author_id` → `identity_user`, `company_id` → `core_company`, `reconciliation_id` → `treasury_cash_reconciliation`
- Ограничения: CHECK `CHECK ((NOT (text = ''::text)))`
- Индексы: 4 (`treasury_reconciliation_note_author_id_a37a1a0e`, `treasury_reconciliation_note_company_id_ba08a8af`, `treasury_reconciliation_note_reconciliation_id_ba91f725`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `treasury_reconciliation_note_immutable`

#### `treasury_reservation`

- Назначение: Резерв под заявку по фонду валюты компании (решение №6). Не проводка: денежный остаток не меняется.
- Модель: `treasury.Reservation`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`
- Ограничения: CHECK `CHECK (((amount >= (0)::numeric) AND (amount <= initial_amount)))`
- Индексы: 4 (`reservation_one_active_per_request`, `treasury_reservation_company_id_2f84fe89`, `treasury_reservation_created_by_id_191d2fb8`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `treasury_reservation_immutable`

#### `treasury_reservation_event`

- Назначение: История изменений резерва (создание, уменьшение, освобождение, восстановление).
- Модель: `treasury.ReservationEvent`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`, `reservation_id` → `treasury_reservation`
- Индексы: 4 (`treasury_reservation_event_company_id_aea5cfef`, `treasury_reservation_event_created_by_id_b3ba0e74`, `treasury_reservation_event_reservation_id_e7f4f55f`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL)
- Права `fin_app`: SELECT, INSERT
- Триггеры: `treasury_reservation_event_immutable`

#### `treasury_transfer`

- Назначение: Передача денег между счетами через 1040 с подтверждением получателя.
- Модель: `treasury.Transfer`
- Связи: `company_id` → `core_company`, `created_by_id` → `identity_user`, `from_account_id` → `treasury_money_account`, `receive_entry_id` → `ledger_journal_entry`, `receiver_id` → `identity_user`, `send_entry_id` → `ledger_journal_entry`, `sender_id` → `identity_user`, `to_account_id` → `treasury_money_account`
- Ограничения: CHECK `CHECK (((received_amount IS NULL) OR ((received_amount >= (0)::numeric) AND (received_amount <= amount))))`; CHECK `CHECK ((amount > (0)::numeric))`; UNIQUE `UNIQUE (company_id, idempotency_key)`; UNIQUE `UNIQUE (company_id, number)`
- Индексы: 13 (`transfer_idem_unique`, `transfer_number_unique`, `treasury_tr_company_0c1e26_idx`, `treasury_tr_company_f3e412_idx`, `treasury_transfer_company_id_d95ae8fa`, `treasury_transfer_created_by_id_c2184b47`, `treasury_transfer_from_account_id_1b39fcef`, `treasury_transfer_receive_entry_id_13d92561`, `treasury_transfer_receiver_id_5c7c7b4f`, `treasury_transfer_send_entry_id_9fcc6ec5`, `treasury_transfer_sender_id_79b578cd`, `treasury_transfer_to_account_id_e2654714`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `treasury_transfer_immutable`

#### `treasury_transfer_hidden_side`

- Назначение: Счета конфиденциальной стороны передачи. RLS: строки существуют только для CEO (D-17).
- Модель: `treasury.TransferHiddenSide`
- Связи: `company_id` → `core_company`, `from_account_id` → `treasury_money_account`, `to_account_id` → `treasury_money_account`, `transfer_id` → `treasury_transfer`
- Ограничения: UNIQUE `UNIQUE (transfer_id)`
- Индексы: 5 (`treasury_transfer_hidden_side_company_id_5577ab0b`, `treasury_transfer_hidden_side_from_account_id_e25f498c`, `treasury_transfer_hidden_side_to_account_id_60ef13bb`, `treasury_transfer_hidden_side_transfer_id_key`)
- Изоляция: по компании (`company_id`); RLS включена, FORCE; политики: `company_isolation` (ALL), `confidential_ceo_only` (ALL)
- Права `fin_app`: SELECT, INSERT, UPDATE
- Триггеры: `treasury_transfer_hidden_side_immutable`

