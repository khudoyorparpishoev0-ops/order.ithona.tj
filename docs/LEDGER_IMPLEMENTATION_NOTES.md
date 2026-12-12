# LEDGER_IMPLEMENTATION_NOTES — контракт реализации `ledger` и `treasury` (T1)

Владелец: AGENT-02. Потребители: AGENT-03 (`requests`, `accountable`, `projects`, `receivables`), AGENT-05 (тесты).
Основание: `CLAUDE.md` §1, §5, §9–11; `FINANCIAL_MODEL.md`; `ACCOUNTING_RULES.md` (раздел 15 — коды операций).
Сигнатуры ниже — контракт. Изменение — только через ORCHESTRATOR.

## 1. Модели

### `ledger`
| Модель | Ключевые поля |
|---|---|
| `Account` | `code` (уник. в компании), `name`, `type` (`ASSET`/`LIABILITY`/`EQUITY`/`INCOME`/`EXPENSE`), `is_confidential`, `is_money` |
| `JournalEntry` | `number` (уник. в компании и году), `entry_date`, `fact_date`, `posted_at`, `operation_type`, `status` (`POSTED`/`REVERSED`), `reversal_of`, `reversed_by`, `source_type`, `source_id`, `idempotency_key` (уник. в компании), `description`, `created_by`, `approved_by`, `adjustment_id`, `is_confidential`, `is_historical`, `doc_confirmation`, `import_batch_id` |
| `EntryLine` | `entry`, `account`, `side` (`DEBIT`/`CREDIT`), `currency`, `amount`, `fx_rate`, `fx_rate_source`, `fx_rate_date`, `amount_base`, аналитики: `money_account_id`, `employee_id`, `counterparty_id`, `project_id`, `budget_item`, `expense_category_id`, `payment_request_id`, `loan_id` |
| `FiscalPeriod` | `period_type` (`DAY`/`MONTH`/`YEAR`), `start_date`, `end_date`, `status` (`OPEN`/`CLOSED`/`REOPENED`), `money_account` (только для `DAY`) |
| `OpeningSource` | одна строка на компанию: `mode` (`PROVISIONAL`/`HISTORICAL`/`FINAL_NO_HISTORY`), `provisional_entry` |

Все модели — `CompanyScopedModel` (UUID v7, `company`, RLS). Аналитики строк — UUID без FK на чужие модули (FK добавляются после слияния модулей-целей).

### `treasury`
| Модель | Ключевые поля |
|---|---|
| `MoneyAccount` | `kind` (`CEO_ON_HAND`/`HOME_CASH`/`OFFICE_CASH`/`BANK`/`TRANSIT`/`ACCOUNTABLE`), `name`, `currency`, `ledger_account` (1005/1010/1020/1030/1040/1100), `responsible_user`, `employee_id` (для `ACCOUNTABLE`), `is_confidential`, `is_active`, `last_reconciled_at` |
| `MoneyAccountBalance` | `money_account` (1:1), `balance` (`CHECK >= 0`), `balance_base`, `updated_entry` |
| `Transfer` | `number`, `from_account`, `to_account`, `currency`, `amount`, `received_amount`, `purpose`, `status` (канон §6), `sender`, `receiver`, `sent_at`, `confirmed_at`, `payment_request_id`, `kind` (`REGULAR`/`ADVANCE_ISSUE`/`ADVANCE_RETURN`/`INSTANT`), `is_confidential`, `comment` |
| `Reservation` | `payment_request_id` (уник. для активного), `currency`, `amount`, `funding_mode` (`FUNDED`/`FUTURE_FUNDING`), `status` (`ACTIVE`/`RELEASED`), `money_account_id` (справочно) |
| `ReservationEvent` | `reservation`, `delta`, `reason`, `entry_id`, `created_by` |
| `CashReconciliation` | `money_account`, `day`, `opening`, `received`, `issued`, `paid`, `returned`, `fx_in`, `fx_out`, `calculated`, `actual`, `difference`, `explanation`, `status` (`OPEN`/`MATCHED`/`DISCREPANCY`), `confirmed_by` |
| `FxExchange` | `from_account`, `to_account`, `amount_from`, `amount_to`, `actual_rate`, `fee`, `fee_currency`, `exchanged_at`, `responsible` |

Курсы (`fx_rate`) — модель `core` (AGENT-01); `treasury` читает через `core.selectors.get_rate(currency, on_date)`.

## 2. Сервисы `ledger.services`

```python
@dataclass(frozen=True)
class Line:
    account: str                # код счёта плана, например "1020"
    side: Literal["DEBIT", "CREDIT"]
    amount: Decimal             # в валюте строки, >= 0
    currency: str = "TJS"
    amount_base: Decimal | None = None   # None => amount * fx_rate, округление ROUND_HALF_UP до 0.01
    fx_rate: Decimal | None = None       # None для TJS => 1
    fx_rate_source: str | None = None    # NBT / MANUAL / ACTUAL_DEAL / CARRYING
    fx_rate_date: date | None = None
    money_account_id: UUID | None = None
    employee_id: UUID | None = None
    counterparty_id: UUID | None = None
    project_id: UUID | None = None
    budget_item: str | None = None
    expense_category_id: UUID | None = None
    payment_request_id: UUID | None = None
    loan_id: UUID | None = None

def post_entry(*, company_id: UUID, actor_id: UUID, operation_type: str,
               entry_date: date, lines: Sequence[Line], idempotency_key: str,
               description: str = "", fact_date: date | None = None,
               source_type: str = "", source_id: UUID | None = None,
               approved_by_id: UUID | None = None, adjustment_id: UUID | None = None,
               is_historical: bool = False, doc_confirmation: str = "NOT_APPLICABLE",
               import_batch_id: UUID | None = None,
               allow_negative_balance: bool = False) -> JournalEntry

def reverse_entry(*, company_id: UUID, actor_id: UUID, entry_id: UUID,
                  adjustment_id: UUID, idempotency_key: str,
                  entry_date: date | None = None, reason: str) -> JournalEntry
```

Поведение `post_entry`:
1. Вызывается только внутри `transaction.atomic()` вызывающего сервиса; сам открывает savepoint.
2. Идемпотентность: существующая проводка с тем же `(company_id, idempotency_key)` возвращается без изменений, если совпадает отпечаток (тип, дата, строки); иначе `IdempotencyConflict`.
3. Проверки: счета существуют; обязательные аналитики по счёту (`FINANCIAL_MODEL.md` п. 2.3); Σ Дт `amount_base` = Σ Кт `amount_base`; одновалютная валютная проводка сбалансирована и в валюте; `operation_type` из перечня; период `entry_date` открыт (`PeriodClosed`), для `is_historical` — исторический год.
4. Блокирует затронутые `MoneyAccount` (по возрастанию id) — если вызывающий их ещё не заблокировал, — обновляет `MoneyAccountBalance`; отрицательный остаток → `InsufficientFunds` (кроме `allow_negative_balance` при утверждённой корректировке).
5. `is_confidential` вычисляется: любая строка по 1005, 1010, 2050, 2060, 3010 или по конфиденциальному `money_account`.
6. Номер — из нумератора `core` в той же транзакции. Запись в `audit` — в той же транзакции.

`reverse_entry`: зеркальная проводка `operation_type = REVERSAL`, `reversal_of = исходная`; исходной ставится `status = REVERSED`, `reversed_by`. Повторное сторно → `AlreadyReversed`. Без `adjustment_id` — отказ (исключение: `TRANSFER_REVERSE` и замена `OPENING_PROVISIONAL`, у которых своё основание).

Исключения (`ledger.exceptions`): `UnbalancedEntry`, `MissingAnalytics`, `UnknownAccount`, `UnknownOperationType`, `PeriodClosed`, `InsufficientFunds`, `IdempotencyConflict`, `AlreadyReversed`.

Селекторы (`ledger.selectors`): `account_balance(company_id, code, *, on_date=None, **analytics) -> Balance(amount_by_currency, amount_base)`, `turnover(company_id, code, date_from, date_to, **analytics)`, `trial_balance(company_id, on_date)`. Вызов с конфиденциальным счётом без роли CEO → пусто (RLS) — вызывающий не получает даже факта существования.

## 3. Сервисы `treasury.services` (вызывает AGENT-03)

```python
def create_transfer(*, company_id, actor_id, from_account_id, to_account_id, amount, purpose,
                    idempotency_key, payment_request_id=None, kind="REGULAR", comment="") -> Transfer
def send_transfer(*, company_id, actor_id, transfer_id, idempotency_key) -> Transfer            # Дт 1040 / Кт источник
def confirm_transfer(*, company_id, actor_id, transfer_id, received_amount, idempotency_key) -> Transfer  # Дт получатель / Кт 1040; меньше суммы => DISCREPANCY
def cancel_transfer(*, company_id, actor_id, transfer_id) -> Transfer                           # только из CREATED
def instant_transfer(*, company_id, actor_id, from_account_id, to_account_id, amount, purpose, idempotency_key) -> Transfer  # только CEO, между CEO_ON_HAND / HOME_CASH / BANK

def pay_from_account(*, company_id, actor_id, money_account_id, amount, counterparty_id,
                     payment_request_id, operation_type, entry_date, idempotency_key,
                     project_id=None, over_limit=False, description="") -> JournalEntry      # Дт 1210 / Кт счёт (включая ACCOUNTABLE)
def receive_to_account(*, company_id, actor_id, money_account_id, amount, credit_line: Line,
                       operation_type, entry_date, idempotency_key, description="") -> JournalEntry  # Дт счёт / Кт переданная строка

def create_reservation(*, company_id, actor_id, payment_request_id, currency, amount, funding_mode) -> Reservation
def consume_reservation(*, company_id, actor_id, payment_request_id, amount, reason, entry_id=None) -> Reservation  # оплата напрямую, выдача под отчёт
def restore_reservation(*, company_id, actor_id, payment_request_id, amount, reason, entry_id=None) -> Reservation  # возврат в кассу по открытой заявке
def release_reservation(*, company_id, actor_id, payment_request_id, reason) -> Reservation                        # отмена, закрытие

def free_funds(*, company_id, currency) -> FundSnapshot(total, reserved_funded, free, unfunded)   # только CEO-контекст
def has_sufficient_funds(*, company_id, currency, amount) -> bool                                 # без раскрытия сумм
```

Как `requests` / `accountable` используют ядро:
- **Утверждение заявки:** блокирует `payment_request` → `budget` → вызывает `has_sufficient_funds`, затем `create_reservation` (`FUNDED` или `FUTURE_FUNDING` по выбору CEO).
- **Выдача под отчёт:** `create_transfer(kind="ADVANCE_ISSUE", to_account=ACCOUNTABLE сотрудника, payment_request_id=…)` → `send_transfer` (кассир) → `confirm_transfer` (сотрудник); резерв заявки уменьшает сам `treasury` при **отправке** (`send_transfer`, как в `ACCOUNTING_RULES.md` §3), а не при подтверждении; владельцу `consume_reservation` для выдач вызывать не нужно.
- **Оплата:** `pay_from_account(...)` с кодом `PAY_CASHIER` / `PAY_ACCOUNTABLE` / `PAY_BANK` / `PAY_HOME` / `PAY_CEO`; для прямых оплат (не из подотчёта) `requests` вызывает `consume_reservation`.
- **Признание расхода после проверки документа:** `ledger.services.post_entry(operation_type="EXPENSE_RECOGNIZE", entry_date=…, fact_date=received_on, lines=[Дт расход, Кт 2010])`, затем зачёт `SUP_OFFSET` (Дт 2010 / Кт 1210) — оба вызова делает `requests` в одной транзакции. Выбор `entry_date` при закрытом периоде — `ledger.selectors.posting_date_for(company_id, fact_date, today)`.
- **Возврат в кассу:** `create_transfer(kind="ADVANCE_RETURN", …)`; при подтверждении — `restore_reservation`, если заявка открыта.
- **Отмена / закрытие:** `release_reservation`.

## 4. Порядок блокировок (канон §1.5)

`payment_request` (по возрастанию id) → `budget` → `money_account` (по возрастанию id, включая `ACCOUNTABLE` и `TRANSIT`) → `reservation` → прочие. Вызывающий блокирует свои строки (`payment_request`, `budget`) до вызова сервисов ядра; ядро блокирует `money_account` и `reservation`. Проверки остатков и лимитов — только после блокировок. `lock_timeout` 5 с.

## 5. Инварианты и тесты (T1)

| Тест | Инвариант (`FINANCIAL_MODEL.md` §9) |
|---|---|
| L-01 | 1: баланс каждой проводки; небалансная отклоняется приложением |
| L-02 | 1: отложенный триггер БД отклоняет небалансную вставку в обход сервиса |
| L-03 | 4: UPDATE и DELETE проведённой проводки и строк отклоняются триггером (в том числе владельцем таблицы) |
| L-04 | 5: повтор с тем же ключом — одна проводка; тот же ключ с другим телом — конфликт |
| L-05 | 16: сторно зеркально, исходная `REVERSED`, повторное сторно запрещено |
| L-06 | 15: проводка в закрытый период отклоняется; после `REOPENED` проходит |
| L-07 | 2, 20: property-тест (hypothesis) — после любой последовательности операций Σ Дт = Σ Кт, баланс сходится |
| L-08 | обязательные аналитики по счетам |
| L-09 | 23: признак конфиденциальности вычисляется по счетам |
| L-10 | 19: строки и заголовок одной компании; чужая компания не видна (RLS) |
| T-01 | 6, 14: остаток счёта ≥ 0; кэш остатков равен пересчёту из журнала |
| T-02 | 8, 9: передача через 1040 — сумма не в двух кассах; сальдо 1040 = незавершённые передачи |
| T-03 | передача: расхождение, отмена только из `CREATED`, подтверждает только получатель |
| T-04 | 24: мгновенная передача только CEO и только между разрешёнными видами счетов |
| T-05 | конкурентность: две одновременные оплаты с одного счёта не уводят остаток в минус (потоки, реальный PostgreSQL) |
| T-06 | 10, 17f: резерв — создание, расход, восстановление, освобождение; свободные средства по фонду валюты |
| T-07 | 7: обмен валют — балансовая стоимость, курсовая разница, комиссия |
| T-08 | сверка кассы: расчётный остаток из журнала, расхождение не исправляется автоматически |
| T-09 | 22: единственный источник остатков — `OPENING_PROVISIONAL` и режимы `OpeningSource` |
| T-10 | 1005 и 1010 не видны и не выдаются ролям, отличным от CEO (селекторы, RLS) |

## 6. `operation_type` для T1

`OPENING_PROVISIONAL`, `CUST_ADVANCE`, `REVENUE_ACCEPT`, `ADVANCE_OFFSET`, `CUST_PAYMENT`, `CUST_REFUND_ADV`,
`TRANSFER_SEND`, `TRANSFER_RECEIVE`, `TRANSFER_RECEIVE_PART`, `TRANSFER_DISC_RETURN`, `TRANSFER_DISC_LOSS`, `TRANSFER_DISC_EMPLOYEE` (не реализован), `TRANSFER_INSTANT`,
`ADV_ISSUE_SEND`, `ADV_ISSUE_RECEIVE`, `ADV_ISSUE_BANK`, `ADV_ISSUE_CEO`, `ADV_RETURN_SEND`, `ADV_RETURN_RECEIVE`,
`PAY_CASHIER`, `PAY_ACCOUNTABLE`, `PAY_BANK`, `PAY_HOME`, `PAY_CEO`, `SUP_OFFSET`,
`EXPENSE_RECOGNIZE`, `EXPENSE_RECOGNIZE_CEO`, `PURCHASE_ON_CREDIT`, `ASSET_RECOGNIZE`, `PURCHASE_RETURN`, `SUP_REFUND_ACC`, `SUP_REFUND_CASH`,
`FX_BUY`, `FX_SELL`, `FX_FEE`, `BANK_FEE`, `CASH_SHORTAGE`, `CASH_SHORTAGE_EMPLOYEE`, `CASH_SURPLUS`, `REVERSAL`, `CORRECTION`.

Полный перечень (включая T2: зарплата, займы, директор, история, переоценка, закрытие года) хранится в `ledger/operation_types.py` сразу, чтобы T2 не требовал миграции перечня.

## 7. Что нужно от AGENT-01 до начала кода

`core.models.UUIDModel`, `CompanyScopedModel`, `MoneyField`; `core.Company`, `core.Currency`, `core.FxRate` и `core.selectors.get_rate`; нумератор `core.services.next_number(company_id, sequence, year)`; контекст запроса (`company_id`, `user_id`, `role`) и установка `SET LOCAL app.*` для RLS; `audit.services.record(...)`; тестовые фикстуры компании и пользователей пяти ролей.

## 8. Корректировки, закрытие периодов, источник остатков (реализовано 11.12.2026)

### 8.1. `adjustments` — для всех модулей

- Проводка с `adjustment_id` проходит `post_entry`, только пока корректировка существует в компании и находится в `APPROVED` (момент проведения). Несуществующая, только запрошенная или уже проведённая корректировка → `adjustment_not_approved` (422). Повтор по тому же ключу идемпотентности возвращает прежнюю проводку.
- `adjustments.services.request_adjustment(company_id, actor_id, target_type, target_id, reason, idempotency_key, corrected_data=None)`; `approve_adjustment(company_id, actor_id, adjustment_id, comment="", resolution=None)` — утверждение и проведение одной транзакцией (`REQUESTED → APPROVED → POSTED`), ошибка проведения откатывает утверждение; `reject_adjustment(...)` — причина обязательна.
- Цели (`target_type`): `journal_entry` (сторно либо сторно + `CORRECTION` со строками из `corrected_data.lines`), `cash_reconciliation` (`CASH_SHORTAGE` Дт 6090 / Кт касса или `CASH_SURPLUS` Дт касса / Кт 6090 на сумму расхождения), `transfer` (`resolution`: `RETURN` / `LOSS`).
- Запрашивают CEO, ACCOUNTANT, CASHIER — только по своим операциям; утверждает и отклоняет только CEO; собственный запрос директора отмечается `self_approved`. Для остальных ролей раздела нет (404).
- Модуль-владелец может запретить сторно по корректировке для проводок со своим порядком исправления: `ledger.hooks.register_reversal_guard(fn(entry) -> str | None)`. Казначейство запрещает его для проводок передач и обмена.
- В тестах других модулей: `apps.adjustments.testing.approved_adjustment(company, ceo, target_type="journal_entry", target_id=None)`.

### 8.2. Закрытие периодов

- `ledger.services.close_check(company_id, period_type, start_date) -> list[CloseIssue]`; `close_period(...)` для `MONTH`/`YEAR` — только CEO, только завершившийся календарный период, при блокирующих пунктах — `period_close_blocked` (422) с перечнем; неблокирующие пункты записываются в аудит закрытия. `reopen_period` — только CEO с причиной; месяц закрытого года открывается только после переоткрытия года.
- Свои пункты чек-листа модуль подключает так: `ledger.hooks.register_close_check(fn(company_id, period_type, start_date, end_date) -> list[CloseIssue])`, `CloseIssue(code, title, count, blocking, items)` — из `apps.ledger.periods`. AGENT-03: оплаты `over_limit` без решения (блокирует), незакрытые заявки, сальдо 1210/2010, подотчёт с просрочкой (не блокируют, показываются).
- Уже подключено: сбалансированность книги, «все месяцы года закрыты», дни кассы без сверки, несверенный банк, неурегулированные расхождения сверки, неподтверждённые передачи, расхождение кэша остатков с книгой, нерассмотренные корректировки (все блокируют); остатки подотчёта (не блокируют).

### 8.3. Источник остатков

- `ledger.services.opening_source_state(company_id)` — режим и проверка инварианта «активен ровно один источник».
- Историческая проводка (`is_historical=True`) вне замены допустима только при режиме `HISTORICAL`; при `PROVISIONAL` и `FINAL_NO_HISTORY` — `opening_source_conflict`.
- `switch_opening_source(company_id, actor_id, historical_entries, import_batch_id, idempotency_key, reason, backup_reference, reconciliation_entries=())` — одна транзакция: проводки истории, `HISTORY_RECONCILIATION`, сторно всех действующих `OPENING_PROVISIONAL`, смена режима. Остатки каждой статьи активов и обязательств (в валюте и в TJS) после замены обязаны совпасть с остатками до неё, иначе полный откат.
- `finalize_without_history(company_id, actor_id, reason)` — режим `FINAL_NO_HISTORY`, только решением директора.

### 8.4. Не реализовано

- `YEAR_CLOSE` (сворачивание 4xxx–6xxx на 3020) и переоценка валютных статей при закрытии месяца.
- `TRANSFER_DISC_EMPLOYEE`, `CASH_SHORTAGE_EMPLOYEE`: требуют решения директора по счёту 1110.
- Проверка свежей резервной копии перед заменой источника остатков: сервис принимает только ссылку на копию (`backup_reference`), саму копию не проверяет.
- Маршруты `/history/reconciliation/approve`, `/history/switch-opening-source`: сервис есть, API появится вместе с импортом истории.
- Заголовок `Idempotent-Replay`, лимиты обмена валют, `/fx-revaluations`.

## 9. Валюта, закрытие года, API истории, точки расширения (реализовано 11.12.2026, волна 3)

### 9.1. Для AGENT-03 (`accountable`, `requests`, `receivables`)

- `treasury.selectors.transfer_state(company_id, transfer_id) -> TransferInfo | None`, `transfer_states(company_id, ids) -> dict` — состояние передачи **без счетов и участников** (`id, number, kind, status, currency, amount, received_amount, payment_request_id, sent_at, confirmed_at, discrepancy_resolution, resolved_at`). От роли не зависит; права на показ связанной записи проверяет вызывающий модуль. Конфиденциальную передачу RLS по-прежнему скрывает от не-CEO (вернётся `None`).
- `treasury.hooks.register_transfer_listener(fn(event, info))` — событие `SENT | RECEIVED | DISCREPANCY | CANCELLED | RESOLVED` в транзакции команды; исключение слушателя откатывает команду. Статус выдачи под отчёт можно обновлять слушателем, даже если передачу подтвердили напрямую через API казначейства.
- `treasury.services.pay_out_from_account(*, company_id, actor_id, money_account_id, amount, debit_line, operation_type, entry_date, idempotency_key, description="", approved_by_id=None, source_type="", source_id=None)` — выплата Дт переданная строка / Кт деньги (зеркало `receive_to_account`). Разрешённые типы — `PAYOUT_OPS` (`CUST_REFUND_ADV`, `CUST_REFUND_REV`, `TAX_PAY`, `BANK_FEE`, `PAYROLL_*`, `LOAN_*`, `OWNER_LOAN_REPAY`, `DIR_*`). Для валютного счёта разница между стоимостью погашаемой статьи и балансовой стоимостью денег идёт на 4030/6050. Возврат аванса заказчику следует перевести на этот сервис вместо прямого `post_entry`.
- Существующие сигнатуры не менялись.

### 9.2. Курсы и переоценка (`treasury/fx.py`)

- `record_rate` (только CEO, `MANUAL`), `list_rates`, `rate_row`; записи курса только добавляются. `NbtRateLoader` — каркас без сетевого вызова (`set_nbt_loader`), `sync_nbt_rates` без настроенного загрузчика отвечает `fx_source_not_configured`.
- `revalue(company_id, actor_id, as_of, idempotency_key, currencies=None)` — по одной проводке `FX_REVAL_GAIN`/`FX_REVAL_LOSS` на статью (`amount = 0`, `amount_base = Δ`), статьи: 1005–1040, 1100, 1200, 2010, 2040, 2041, 2050; 1210 и 2020 не переоцениваются. Запись `FxRevaluation` неизменяема, видна только CEO.
- Переоценка **не сторнируется** в следующем периоде (FINANCIAL_MODEL п. 3.5): меняется балансовая стоимость. Ошибочный курс исправляется новой записью курса и новой переоценкой; сторно корректировкой запрещено.
- Закрытие месяца выполняет переоценку на последний день (`ledger.hooks.register_close_action`); нет курса при валютных остатках — блокирующий пункт `fx_rate_missing`, курс не на дату закрытия — неблокирующий `fx_rate_stale`.
- Строка с `amount = 0` не считается движением закрытого дня кассы (сверка фиксирует фактический остаток в валюте, переоценка его не меняет).
- Лимиты обмена: `CompanySettings.fx_exchange_limit_per_operation` / `_per_day`. Строгий вариант до решения директора: пока хотя бы один не задан, обмен выполняет только CEO.

### 9.3. Закрытие года

- `close_period(YEAR)` проводит `YEAR_CLOSE` датой 31.12: сальдо счетов доходов и расходов (по каждому набору аналитик) и сальдо 3090 сворачиваются на 3020. Проводка конфиденциальна (полный результат года), как и её сторно.
- После переоткрытия года прежняя `YEAR_CLOSE` сторнируется и строится заново при повторном закрытии. Сторно корректировкой запрещено.
- 2026 год не закрывается, пока источник остатков `PROVISIONAL` (пункт `opening_source_provisional`): иначе закрытие свернуло бы временные остатки.

### 9.4. API истории и резервная копия

- `POST /history/switch-opening-source` (CEO, step-up, `Idempotency-Key`): `import_batch_id`, `reason`, `backup_reference`, `historical_entries[]`, `reconciliation_entries[]`, `expected_balances[]` (контроль вызывающего: счёт, валюта, остаток в валюте со знаком дебета). Несовпадение — `422 opening_source_conflict`, ничего не меняется.
- `POST /history/reconciliation/approve` (CEO, step-up): `reason`, `items[]` — строки доведения до факта; корреспонденция 3090, дата 31.12.2026. Доступно только после замены (до неё расхождения входят в пакет).
- `backup_reference` — имя каталога копии в `BACKUP_DIR`. `ledger.backup_check.verify_backup` проверяет манифест `fin-backup/1`: база та же, копия не старше 24 ч, размер и sha256 каждого файла. Иначе `422 backup_not_verified`. Расшифровка и пробное восстановление остаются за `infra/backup/verify.sh` с ключом.

### 9.5. Прочее

- Командные POST treasury/ledger/adjustments обёрнуты `core.idempotency`: повтор отдаёт сохранённый ответ с заголовком `Idempotent-Replay: true`; тот же ключ с другим запросом — `409 idempotency_key_reused`; отказ не запоминается.
- `/treasury/summary`: `balance_on_accounts`, `in_transit`, `balance_with_transit`; `balance_total` = `balance_on_accounts` (совместимость).
- Новые маршруты для матрицы прав (AGENT-05): `GET /fx-rates` (все роли), `POST /fx-rates`, `POST /fx-rates/sync`, `GET|POST /fx-revaluations`, `GET /fx-revaluations/preview`, `POST /history/switch-opening-source`, `POST /history/reconciliation/approve` (только CEO, остальным 404).

### 9.6. Не реализовано / ограничения

- Переоценка задним числом считает остатки по книге на дату; если после этой даты валюта уже выбыла, поправка стоимости ляжет на текущий остаток и выровняется следующей переоценкой.
- `YEAR_CLOSE` внутри пакета замены источника остатков (ACCOUNTING_RULES §13) не выполняется: 2026 год закрывается отдельной командой после замены.
- Загрузчик НБТ — только каркас; фоновая задача по расписанию не подключена.
- `TRANSFER_DISC_EMPLOYEE`, `CASH_SHORTAGE_EMPLOYEE` ждут решения по счёту 1110.

## 10. Обработчик владельца при сторно, защита в глубину, сверка истории (реализовано 12.12.2026, волна 4)

### 10.1. Сторно проводок заявки: контракт для AGENT-03 (`apps.adjustments.hooks`)

Корректировка проводит сторно сразу при утверждении. Чтобы модуль-владелец объекта (заявка) пересчитал свои
показатели в той же транзакции, он регистрирует обработчик своего `source_type`:

```python
from apps.adjustments import hooks

hooks.register_reversal_handler("payment_request", before=lock_and_check, after=recalculate)
```

| Функция | Когда вызывается | Что получает | Что делает |
|---|---|---|---|
| `before(*, company_id, actor_id, adjustment, entry)` | в `approve_adjustment`, до блокировки денежных счетов и строки корректировки; корректировка ещё `REQUESTED` | исходную проводку `entry` (`JournalEntry`) | захватывает `SELECT … FOR UPDATE` заявки и бюджета (порядок канона §1.5: `payment_request` → `budget` → деньги); может отказать исключением (`apps.adjustments.exceptions.NotAdjustable`) — тогда ничего не проводится |
| `after(*, company_id, actor_id, adjustment, entry, reversal, correction)` | после сторно и корректирующей проводки, до перевода корректировки в `POSTED`; корректировка `APPROVED` | `reversal` — сторнирующая проводка; `correction` — корректирующая (`None` для чистого сторно) | пересчитывает «оплачено», «признано», резерв, занятость бюджета; любое исключение откатывает утверждение, сторно и корректирующую проводку |

Правила:

- Обработчик вызывается только для корректировок с целью `journal_entry`, у исходной проводки которых
  `source_type` совпадает с зарегистрированным. `before` необязателен.
- Корректирующая проводка сохраняет `source_type`/`source_id` исходной — связь с заявкой не теряется.
- Повторное утверждение уже проведённой корректировки обработчик не вызывает.
- Обработчик **не отменяет** запрет `ledger.hooks.register_reversal_guard`. Сейчас `requests` держит запрет на
  весь `source_type="payment_request"`; чтобы исправление оплаты и признанного расхода стало возможным,
  AGENT-03 регистрирует обработчик и снимает (или сужает) запрет.
- `audit.record` в обработчике вызывать после своих изменений (как и везде — после `post_entry`).
- Тесты контракта: `backend/apps/adjustments/tests/test_owner_handler.py`.

### 10.2. Защита в глубину на уровне БД (AUDIT_FINDINGS D-15, D-16, D-10)

- **Запечатывание проводки (D-15).** `journal_entry.lines_sealed`: `post_entry` выставляет `true` после записи
  строк. Триггер `ledger_entry_line_seal` отклоняет `INSERT` строки в запечатанную (или невидимую роли)
  проводку; отложенный триггер баланса не даёт зафиксировать незапечатанную проводку; «распечатать» нельзя.
  Прямой SQL-тест, создающий проводку в обход сервиса, обязан сам выставить `lines_sealed = true` после строк.
- **Пометка REVERSED (D-15).** Допустима только со ссылкой на проводку `REVERSAL`, у которой `reversal_of_id`
  равен этой проводке.
- **DELETE (D-16).** Триггеры `<таблица>_immutable` на DELETE: `ledger_journal_entry`, `ledger_account`,
  `ledger_fiscal_period`, `ledger_opening_source`, `treasury_money_account`, `treasury_money_account_balance`,
  `treasury_transfer`, `treasury_reservation`. По этому признаку `core.rls.grant_app_role` отзывает у `fin_app`
  право DELETE. Штатного удаления этих строк в приложении нет.
- **Номера (D-10).** Конфиденциальные проводки и скрытые передачи (обе стороны — счета директора) нумеруются
  отдельным рядом от `1 000 000 001` (`ledger.services.CONFIDENTIAL_NUMBER_BASE`). Общий ряд номеров скрытыми
  операциями директора не расходуется. Ограничение: операции других сотрудников (не скрытые) по-прежнему
  занимают номера общего ряда.
- **Не сделано — D-17.** Строка `treasury_transfer` по-прежнему содержит id конфиденциального счёта, видимый
  участнику передачи при прямом чтении под ролью приложения (API поле не отдаёт). Требуется вынос счетов
  скрытой стороны в отдельную таблицу «только CEO» и правка всех чтений `from_account_id`/`to_account_id`
  (в том числе в `accountable`) — отдельная задача.
- **D-14** (TRUNCATE владельцем) — общий механизм AGENT-01, здесь не менялось.

### 10.3. API: закрытые разделы и идемпотентность

- D-13: `/money-accounts`, `/transfers`, `/fx-exchanges` (и их команды) для `CHIEF_ENGINEER` и `REQUESTER` — 404;
  `/cash-reconciliations…` — только `CEO` и `CASHIER`, остальным 404 (раньше — 200 с пустым списком).
  Подотчётные средства сотрудников идут через маршруты `accountable`, не через казначейство.
- D-11: `POST /transfers` с чужим счётом-источником — 404 `not_found` (раньше 403).
- `POST /money-accounts` требует `Idempotency-Key`; повтор отдаёт сохранённый ответ с `Idempotent-Replay: true`.

### 10.4. Замена источника остатков и закрытие 2026 года

Сквозной сценарий закреплён тестом `ledger/tests/test_pilot_history_scenario.py`: временные остатки на
31.12.2026 (день кассы закрыт сверкой) → операции января 2027 → закрытый январь 2027 → замена источника →
закрытие 12 месяцев и 2026 года. Остатки активов и обязательств на 31.12.2026, 01.01.2027, 31.01.2027 и текущую
дату до и после совпадают; проводки 2027 не меняются; 3090 и счета результата 2026 свёрнуты на 3020.

Что пришлось исправить:

- Замена проводит историю и сторно временных остатков датами 2026 года **даже в закрытые периоды** (день кассы,
  закрытый сверкой 31.12.2026). Иначе сторно ушло бы в 2027 год и на 01.01.2027 были бы активны оба источника.
  Исключение действует только внутри `switch_opening_source`; контроль — равенство остатков статей до и после.
- Чек-лист закрытия месяца не требует ежедневной сверки кассы за дни, где движение — только исторические
  проводки и сторно временных остатков: физически сверить 2026 год по дням нельзя, его контроль — сверка на
  31.12.2026.
- Закрытие 2026 года остаётся отдельной командой после замены (не в той же транзакции).

### 10.5. Сверка истории на 31.12.2026

| Маршрут | Что делает |
|---|---|
| `GET /history/summary` | режим источника, число временных и исторических проводок, подтверждённые / неподтверждённые документами, пакеты импорта, закрыт ли 2026 год, инвариант |
| `GET /history/provisional-balances` | действующие временные остатки по объектам учёта |
| `GET /history/reconciliation` | по каждой введённой статье: расчётный остаток по книге на 31.12.2026, фактический, расхождение |
| `PUT /history/reconciliation` | ввод фактических остатков (`items`: `account`, `currency`, `amount`, `money_account_id` / `counterparty_id` / `employee_id`, `note`); свежий второй фактор; повторный ввод заменяет значение |

Все четыре — только CEO, остальным 404. Ввод факта учёт не меняет (таблица `ledger_history_actual_balance`,
RLS, только CEO). Суммы — в естественном знаке счёта (актив — дебетовый остаток, обязательство — кредитовый).
Расхождение закрывает только `POST /history/reconciliation/approve` (или пакет замены).

### 10.6. Переоценка задним числом

- Ручная переоценка (`POST /fx-revaluations`) на дату, после которой уже есть движения валюты, отклоняется:
  `409 fx_revaluation_backdated` (строгий вариант).
- Переоценка при закрытии месяца выполняется всегда. Если валюта после даты закрытия уже выбыла, поправка
  ложится на счёт без валюты и снимается следующей переоценкой; суммарный курсовой результат
  (4030 + 4031 − 6050 − 6051) остаётся верным, смещается только разделение на реализованный и
  нереализованный между двумя месяцами. Закреплено тестом
  `test_backdated_revaluation_strict_for_manual_and_self_correcting_on_close`.

### 10.7. Требование к AGENT-01: `BACKUP_DIR`

`ledger.backup_check.verify_backup` читает каталог копий из настройки Django `BACKUP_DIR` либо переменной
окружения `BACKUP_DIR`. Нужно: (1) `BACKUP_DIR` в `config/settings` (из окружения) и в сервисе backend обоих
compose-файлов, с тем же томом, куда пишет `infra/backup/backup.sh`, только на чтение; (2) `backup.sh` должен
класть рядом с дампом `manifest.json` формата `fin-backup/1` (`created_at`, `database`, `files[{name, size,
sha256}]`, обязательный файл `db.pgc.age`). Без этого замена источника остатков всегда отвечает
`422 backup_not_verified`.

### 10.8. Вопросы директору (правило не менялось)

- **D-12. Кто фиксирует сверку офисной кассы.** Сейчас это может сделать и кассир, и директор. Варианты:
  (а) только кассир, директор читает — строго по матрице прав; минус: при отсутствии кассира день не закрыть;
  (б) оставить как есть, записав в матрицу право директора с отметкой в журнале аудита.
- **D-18. Когда закрывается день кассы.** Сейчас совпавшая сверка сразу закрывает день по счёту: после неё в
  этот день по кассе нельзя ни оплатить, ни принять передачу. Варианты: (а) оставить (строго, сверка — последнее
  действие дня); (б) настраиваемое время закрытия дня (ТЗ §16): сверка фиксирует остаток, день закрывается в
  заданное время, операции после сверки требуют повторной сверки; (в) разрешить директору переоткрыть день с
  причиной.

## 11. Волна 5 (AGENT-02)

### 11.1. D-17: скрытая сторона передачи

- Идентификатор конфиденциального счёта (1005/1010) в строке `treasury_transfer` больше не хранится:
  `from_account_id` / `to_account_id` для такой стороны — `NULL`. Счёт лежит в `treasury_transfer_hidden_side`
  (RLS: политика «только CEO» на всю таблицу, DELETE запрещён триггером). Миграция `treasury/0008` переносит
  существующие строки.
- Читать сторону передачи нужно через `Transfer.source_account_id` / `Transfer.target_account_id`
  (для не-CEO скрытая сторона — `None`). Сигнатуры `transfer_state(s)` и слушателей не менялись.
- Тест: `test_d17_transfer_row_hides_confidential_account_ids_at_db_level` (прямой SQL под ролью кассира).

### 11.2. События аудита

После `post_entry` пишутся в хеш-цепочку: `treasury.opening_balance_set`, `treasury.money_received`,
`treasury.money_paid_out`, `treasury.payment_made`, `treasury.cash_correction_posted`,
`treasury.reservation_created` / `_consumed` / `_restored` / `_released`. Повтор команды с тем же ключом
идемпотентности второго события не создаёт. Тест-перечень команд:
`adjustments/tests/test_audit_coverage.py`.

Порядок блокировок при отправке и подтверждении передачи по заявке: счета → проводка → журнал аудита → резерв
(изменение резерва перенесено после `post_entry`). В `resolve_discrepancy` резерв по-прежнему восстанавливается
до проводки.

### 11.3. Резервная копия

Требование §10.7 выполнено AGENT-01: имя настройки `BACKUP_DIR` и формат `manifest.json` (`fin-backup/1`,
`created_at` вида `%Y%m%dT%H%M%SZ`, `database`, `files[{name, size, sha256, plain_sha256}]`, файл `db.pgc.age`)
совпадают с тем, что читает `ledger.backup_check`. Интеграционный тест на настоящей копии `backup.sh`:
`ledger/tests/test_backup_integration.py`.

### 11.4. Закрытие 2026 и замена источника остатков

Закрытие 2026 года оставлено отдельной командой: оно требует закрытия двенадцати месяцев с чек-листами
директора (блокирующие пункты, переоценка). Включение его в транзакцию замены либо обходило бы чек-лист, либо
делало бы замену невыполнимой при любом блокирующем пункте — это изменение правила, решать директору.

Защита промежутка: после замены источника историческая проводка (`is_historical = true`) принимается только
по утверждённым каналам — сверка истории, утверждённая директором (`approve_history_reconciliation`),
утверждённая корректировка / сторно, закрытие года. Прямой вызов `post_entry` отклоняется
(`OpeningSourceConflict`) и для директора. Тест: `test_no_historical_posting_bypass_between_switch_and_year_close`.

### 11.5a. Состояние расхождений после волны 6

- П. 1 (`TRANSFER_REVERSE`) — `ACCOUNTING_RULES.md` §2 приведён к коду: отказ получателя проводится как `TRANSFER_DISC_RETURN`.
- П. 3 (`OPENING_BALANCE`) — расхождения нет: код операции есть в `operation_types.py` и предназначен для исторической цепочки с 01.01.2026 (модуль `importer`, T2); пилот использует `OPENING_PROVISIONAL`. Документ верен.
- П. 4 (маршруты периодов) — в документах AGENT-02 маршрутов `/periods/{id}/…` нет; фактические `GET /periods/close-check`, `POST /periods/close`, `POST /periods/reopen` описаны в §9; контракт `API_SPECIFICATION.md` ведёт AGENT-04.
- П. 5 (момент уменьшения резерва) — §3 этих заметок исправлен: при отправке.
- П. 2, 6 (1110, 4040, D-12, D-18) — ждут директора, не менялись.

### 11.6. Признак владельца в проводках операций заявки (волна 6)

`receive_to_account(..., source_type="", source_id=None)` — новые необязательные параметры (обратно совместимо).

| Операция заявки | Сервис | `source_type` проводки | Сторно через `/adjustments` |
|---|---|---|---|
| Прямая оплата (касса, банк, CEO) | `pay_from_account` | `payment_request` | обработчик владельца вызывается |
| Оплата из подотчёта | `pay_from_account` (счёт `ACCOUNTABLE`) | `payment_request` | обработчик вызывается |
| Возврат поставщика (в кассу / на подотчёт) | `receive_to_account` | было пусто → теперь задаёт вызывающий (`payment_request`); AGENT-03 должен передать `source_type="payment_request", source_id=req.pk` в `requests.services.refund` | после правки AGENT-03 — вызывается |
| Признание расхода, зачёт аванса | `ledger.post_entry` из `requests` | `payment_request` | вызывается (зачёт отдельно не сторнируется — защита AGENT-03) |
| Выдача под отчёт, возврат подотчёта в кассу | `send_transfer` / `confirm_transfer` | `transfer` | сторно запрещено `reversal_guard`: исправление — обратной передачей или решением расхождения |
| Аванс/поступление заказчика | `receive_to_account` из `receivables` | пусто (можно передать `customer_receipt`) | общее сторно по корректировке, обработчика нет |

`POST /fx-rates` теперь требует свежий второй фактор (403 `mfa_step_up_required`).

### 11.7. Построчная сверка матрицы проводок T1: документ ↔ код ↔ тест (волна 6)

Документ — `ACCOUNTING_RULES.md`; код — фактические строки `Line(...)`; тест — тот, что проверяет корреспонденцию. «=» — совпадает.

| Операция (код) | Дт / Кт в документе | Дт / Кт в коде | Тест |
|---|---|---|---|
| `CUST_ADVANCE` | Деньги (нал. 1005, безнал 1030) / 2020 | = (`receivables.register_receipt` → `receive_to_account`) | `treasury::test_pay_and_receive`, тесты `receivables` |
| `CUST_PAYMENT` | Деньги / 1200; превышение над 1200 — второй строкой на 2020 | Деньги / 1200; превышение — **отдельной проводкой** `CUST_ADVANCE` (Деньги / 2020) | тесты `receivables` |
| `REVENUE_ACCEPT` | 1200 / 4010 | = | тесты `receivables` |
| `ADVANCE_OFFSET` | 2020 / 1200 (авто при приёмке) | = (+ 6050/4030 на курсовую разницу в валюте) | тесты `receivables` |
| `CUST_REFUND_ADV` | 2020 / Деньги | = (`pay_out_from_account`; в валюте + 4030/6050) | `test_pay_out_from_account_customer_refund`, `test_pay_out_in_foreign_currency_books_realized_difference` |
| `TRANSFER_SEND` | 1040 / Деньги-источник | = | `test_t03_home_to_office_through_transit`, `test_t02_office_to_ceo_through_transit` |
| `TRANSFER_RECEIVE` | Деньги-получатель / 1040 | = | те же |
| `TRANSFER_RECEIVE_PART` | Деньги-получатель / 1040 на факт | = (только для обычной передачи; для выдачи/возврата подотчёта частичное получение идёт кодом `ADV_*_RECEIVE` на фактическую сумму) | `test_t03_discrepancy_posts_received_and_keeps_difference_in_transit` |
| `TRANSFER_DISC_RETURN` | Деньги-источник / 1040 | = | `test_transfer_discrepancy_resolved_through_adjustment` |
| `TRANSFER_DISC_LOSS` | 6090 / 1040 | = | `test_t03_discrepancy_loss` |
| `TRANSFER_INSTANT` | 1010 / 1005 и обратно; 1030 / 1005, 1010 | = | `test_t02_ceo_on_hand_to_home_cash_instant`, `test_t02_instant_only_ceo_and_only_allowed_pairs` |
| `ADV_ISSUE_SEND` | 1040 / 1020 | 1040 / счёт-источник (любой разрешённый: 1020, 1030, 1005, 1010) | `test_advance_issue_and_return_move_reservation` |
| `ADV_ISSUE_RECEIVE` | 1100 / 1040 | = | тот же |
| `ADV_ISSUE_BANK`, `ADV_ISSUE_CEO` | 1040 → 1100 / 1030 или 1005, 1010 → 1040 | отдельных кодов нет: те же счета под `ADV_ISSUE_SEND` / `ADV_ISSUE_RECEIVE` | тот же (источник — касса); банк и CEO как источник выдачи отдельным тестом не закреплены |
| `ADV_RETURN_SEND` / `ADV_RETURN_RECEIVE` | 1040 / 1100; 1020 / 1040 | = | тот же |
| `PAY_CASHIER`, `PAY_BANK`, `PAY_CEO`, `PAY_HOME`, `PAY_ACCOUNTABLE` | 1210 / 1020, 1030, 1005, 1010, 1100 | = (вид счёта проверяется по коду операции) | `test_pay_and_receive`, `requests::test_t05_payment_only_for_approved_and_debits_1210_not_expense`, `test_payment_rights_and_confidential_source` |
| `EXPENSE_RECOGNIZE` | Расход (5010/5020/6010/6020) / 2010, после проверки документа, `fact_date` | = | `requests::test_t07_expense_recognized_only_after_verification_with_fact_date`, `test_fact_date_in_closed_period_posts_today_and_keeps_fact_date` |
| `ASSET_RECOGNIZE` | 1500 / 2010 | = | тесты `requests` (отдельное имя теста не сверялось) |
| `SUP_OFFSET` | 2010 / 1210 (+ 6050 / 4030 в валюте) | = | `requests::test_purchase_on_credit_then_payment_does_not_repeat_expense` |
| `SUP_REFUND_CASH` | Деньги / 1210 | = | `requests::test_supplier_refund_within_prepaid_restores_reservation`, `treasury::test_pay_and_receive` |
| `SUP_REFUND_ACC` | 1100 / 1210 | = | тесты `requests`/`accountable` (имя не сверялось) |
| `FX_BUY` | Валюта (по уплаченной сумме TJS) / TJS | = | `test_t17_buy_currency_at_paid_amount` |
| `FX_SELL` | TJS / Валюта по балансовой стоимости; 4030 или 6050 | = | `test_t18_realized_fx_difference_by_average_carrying_cost` |
| `FX_FEE` | 6040 / Деньги | = | `test_t17_*` |
| `FX_REVAL_GAIN` / `FX_REVAL_LOSS` | Статья / 4031; 6051 / Статья | = (по проводке на статью; авансы 1210/2020 не переоцениваются) | `test_revaluation_gain_then_loss_changes_carrying_value_only`, `test_revaluation_covers_debts_not_advances_and_is_ceo_only` |
| `REVERSAL` | зеркально исходной | = | `test_l05_reversal_mirrors_and_marks_original`, `test_t19_reversal_by_approved_adjustment` |
| `CORRECTION` | по правилам нужной операции, в паре со сторно | = | `test_correction_replaces_wrong_amount` |
| `CASH_SHORTAGE` | 6090 / Деньги | = | `test_cash_shortage_only_by_approved_adjustment` |
| `CASH_SURPLUS` | Деньги / 6090 | = (4040 не введён) | `test_cash_surplus_and_confidential_home_cash` |
| `OPENING_PROVISIONAL` | активы / 3090; 3090 / обязательства | = | `test_t01_opening_balance_and_cache_equals_journal`, `test_opening_provisional_single_source` |
| `HISTORY_RECONCILIATION` | статья / 3090 или 3090 / статья | = | `test_switch_reconciliation_entry_closes_difference` |
| `YEAR_CLOSE` | 4xxx / 3020; 3020 / 5xxx, 6xxx; 3090 → 3020 | = | `test_year_close_moves_result_to_3020_and_carries_balances` |

Расхождения (правила не менялись, счета во всех случаях совпадают):
1. `CUST_PAYMENT` с превышением над сальдо 1200: документ — одна проводка с второй строкой на 2020; код — две проводки (`CUST_PAYMENT` и `CUST_ADVANCE`). Владелец — AGENT-03.
2. `ADV_ISSUE_BANK` / `ADV_ISSUE_CEO`: коды есть в перечне, но не используются — выдача из любого источника идёт под `ADV_ISSUE_SEND`/`ADV_ISSUE_RECEIVE`. Отчёты, различающие источник выдачи, должны смотреть на счёт, а не на код.
3. Частичное получение выдачи/возврата подотчёта проводится кодом `ADV_*_RECEIVE`, а не `TRANSFER_RECEIVE_PART`.
4. Сторно признания расхода в `requests` восстанавливает аванс проводкой `CORRECTION` Дт 1210 / Кт 2010 (обратная `SUP_OFFSET`); в матрице документа такой строки нет. Владелец — AGENT-03.
5. Выдача под отчёт из банка и «с рук» директора, `ASSET_RECOGNIZE`, `SUP_REFUND_ACC` — корреспонденция по коду совпадает, но именованным тестом мною не подтверждена.

### 11.5. Расхождения код ↔ документы (правила не менялись)

1. `TRANSFER_REVERSE` (ACCOUNTING_RULES §2): отдельного кода в коде нет. Отказ получателя = `DISCREPANCY`
   с фактической суммой 0, возврат отправителю проводится как `TRANSFER_DISC_RETURN` (те же счета:
   Дт источник / Кт 1040).
2. `TRANSFER_DISC_EMPLOYEE`, `CASH_SHORTAGE_EMPLOYEE`: не реализованы. В матрице проводок корреспонденция
   через 1100, в каноне вопрос о счёте 1110 ждёт директора.
3. `OPENING_BALANCE` в перечне есть, код использует `OPENING_PROVISIONAL` и историческую цепочку (§9.3 канона).
4. Маршруты периодов: `GET /periods/close-check`, `POST /periods/close` вместо `/periods/{id}/…`.
5. Резерв уменьшается при отправке выдачи под отчёт (как в ACCOUNTING_RULES §3), а §3 этих заметок говорит
   «при подтверждении» — верен код.
6. Сверку офисной кассы может зафиксировать и директор (D-12); день кассы закрывается совпавшей сверкой, а не
   по настраиваемому времени (D-18, ТЗ §16).
7. `docs/ROADMAP.json`: A2-09 (закрытие/переоткрытие периодов) отмечена `planned`, хотя реализована и покрыта
   тестами.
8. Коды из перечня, которые пока не проводит ни один модуль (T2 либо ждут решения): `DIR_*`, `LOAN_*`,
   `OWNER_LOAN_RECEIVE`, `PAYROLL_*`, `PURCHASE_RETURN`, `TAX_ACCRUE`, `EXPENSE_RECOGNIZE_CEO`, `OTHER_INCOME`.

Сверка выполнена по кодам операций и перечисленным правилам; построчно каждая строка матрицы проводок с кодом
не сопоставлялась.

## 12. Волна 7 (AGENT-02, 12.12.2026)

### 12.1. API чтения главной книги (только CEO, остальным 404)

| Маршрут (`/api/v1/…`) | Назначение |
|---|---|
| `GET journal-entries` | Журнал проводок; фильтры `date_from`, `date_to`, `account_code`, `operation_type`, `project_id`, `payment_request_id`, `status`; строки и ссылки `reversal_of_id` / `reversed_by_id` |
| `GET journal-entries/{id}` | Карточка проводки со строками |
| `GET chart-of-accounts?on_date=` | План счетов с оборотами и сальдо |
| `GET trial-balance?date_from=&date_to=` | Оборотно-сальдовая ведомость |

### 12.2. Селекторы для `reports` (`ledger.selectors`)

- `chart_with_turnover(company_id, date_from, date_to)` — входящее сальдо, обороты, исходящее сальдо по счетам.
- `turnover_by(company_id, code, date_from, date_to, group_by, **analytics)` — обороты счёта в разрезе аналитики или `currency`.
- `money_flow(company_id, date_from, date_to, *, include_transit=False)` — движение денег по счетам 1005–1040 с корреспондирующим счётом; сумма распределяется пропорционально, остаток округления — на последнюю корреспонденцию.
- `journal(...)`, `entry_with_lines(...)`.

Все суммы — `Decimal`; для роли не-CEO конфиденциальные проводки исключаются. Тест `test_reading.py` сверяет каждый селектор с суммой строк `entry_line`.

### 12.3. `treasury.services.receive_to_account(..., extra_credit_lines=())`

Поступление сверх дебиторки проводится одной проводкой: Дт деньги / Кт 1200 + Кт 2020. `amount` — вся сумма; сумма кредитовых строк обязана ей равняться. Вызовы без `extra_credit_lines` работают как раньше.

### 12.4. Строгий режим тестов

`TEST_AS_APP_ROLE=2` для `ledger`, `treasury`, `adjustments`: данные чужой компании создаются в её `company_context`, действия владельца — в `as_owner()`. Проверка пустого контекста RLS отключает подстановку компании по умолчанию на время проверки.

### 12.5. Раскрытие строк отчёта и исключение типов операций (для `reports`)

- `ledger.selectors.account_lines(company_id, code, date_from, date_to, *, exclude_operation_types=(), limit=None, offset=0, **analytics)` → `{"total", "debit", "credit", "net", "rows": [...]}`. Строка: `entry_id`, `entry_number`, `entry_date`, `fact_date`, `operation_type`, `description`, `status`, `source_type`, `source_id`, `line_no`, `side`, `currency`, `amount`, `amount_base`, `fx_rate`, `signed_base` и все аналитики. Итоги считаются по всей выборке, а не по странице; `net` — в естественном знаке счёта, поэтому сумма раскрытия равна строке отчёта (`turnover` с теми же фильтрами). Для роли не-CEO скрытые счета и скрытые проводки не возвращаются (пустой результат, а не ошибка).
- `turnover`, `turnover_by`, `chart_with_turnover` принимают `exclude_operation_types=(...)`. Для P&L периода передавать `("YEAR_CLOSE",)`: закрывающая проводка года обнуляет счета доходов и расходов и без исключения дала бы нулевой результат года. В `chart_with_turnover` исключение действует только на обороты периода, входящее сальдо считается полностью.

### 12.6. Явный признак конфиденциальности проводки

`ledger.services.post_entry(..., is_confidential=False)`. `True` скрывает проводку целиком, даже если её счета не конфиденциальны (зарплата конфиденциального сотрудника: 6020/2030, выплата с 1020/1030): признак ставится на проводку и все её строки, номер берётся из отдельного ряда, все селекторы и API чтения исключают её для ролей, кроме CEO. Признак только повышает скрытость — проводка по 1005/1010/2050/2060/3010 и `YEAR_CLOSE` остаётся скрытой при любом значении. Сторно наследует признак исходной проводки. Вызовы без параметра работают как раньше.

Владельцам модулей: `treasury.pay_out_from_account` и `receive_to_account` принимают тот же параметр `is_confidential` и передают его в проводку. `payroll` (AGENT-03) должен передавать его в начислении, зачёте, удержании и выплате по ведомости конфиденциального сотрудника. Остаток кассы, который кассир видит и сверяет, такую выплату по-прежнему включает суммой — деньги из кассы ушли физически; скрыты проводка, строки и корреспонденция.

## 13. Волна 8 (12.12.2026)

### 13.1. Погашение валютной дебиторки по курсу дня (находка R2)

`treasury.services.receive_to_account(..., settle_at_rate=False, fx_analytics=None)`. При `settle_at_rate=True` и валютном счёте: дебет денег = сумма × курс (`credit_line.fx_rate`, иначе курс на `entry_date`); каждая кредитовая строка обязана нести `amount_base` (балансовая стоимость — например, сальдо 1200 в TJS по договору); разница — строка 4030 Кт (курс выше) или 6050 Дт (ниже) с аналитикой `fx_analytics` (`counterparty_id`, `project_id`). Без `amount_base` у любой кредитовой строки — `InvalidLine`. В TJS флаг ничего не меняет. Идемпотентность и аудит — как у обычного поступления. Тесты: `test_receive_settle_at_rate_*` (курс выше, ниже, равен; TJS).

### 13.2. Код `PAYROLL_WITHHOLD_ACCOUNTABLE` (решение №84)

Добавлен в `ledger/operation_types.py` и в раздел 15 `ACCOUNTING_RULES.md`: Дт 2030 / Кт 1100. Сервис и проверки (индивидуальное утверждение CEO, основание, документ, законодательный предел, сальдо 1100/2030) реализует `payroll` (AGENT-03).

### 13.3. Фоновая загрузка курсов НБТ под ролью SYSTEM

`treasury.fx.load_nbt_rates_system(company_id, on_date, currencies=None)` и задача `apps.treasury.tasks.load_nbt_rates(company_ids=None, on_date=None)`; расписание — `apps/treasury/schedule.py` (`BEAT_SCHEDULE`, подключает владелец настроек Celery). Выполняется в `rls_context(company, None, SYSTEM_ROLE)` — политика БД AGENT-01 пропускает вставку курса только для CEO и SYSTEM. Идемпотентно по (валюта, дата, `NBT`): существующий курс не перезаписывается; другое значение на ту же дату возвращается в `mismatch` для разбора директором. Без настроенного загрузчика — `{"status": "not_configured"}`, ничего не пишется (сайт НБТ из среды разработки недоступен). Тесты: `test_background_nbt_load_*` (в строгом режиме дополнительно — отказ БД вставке курса из контекста кассира).

## 14. Волна 9 (12–13.12.2026): адресная проверка инвариантов, D-21, D-28

### 14.1. D-21 исправлен: замена остатков сверяется по каждому объекту учёта

`ledger.services.balance_sheet_snapshot(company_id, by_object=False)`. С `by_object=True` ключ снимка — (счёт, валюта, `money_account_id`, `employee_id`, `counterparty_id`, `loan_id`). `switch_opening_source` сравнивает оба снимка — по статьям и по объектам. Перенос денег между двумя счетами одного вида, долга между поставщиками или подотчёта между сотрудниками при совпадающем итоге статьи теперь отклоняется: `opening_source_conflict`, `details.differences` перечисляет объекты. Финансовые правила не изменены — ужесточена только проверка процедуры §9.3. Тесты: `apps/ledger/tests/test_opening.py::test_d21_*` (поставщики, кассы одного вида); тест AGENT-05 `tests/acceptance/test_opening_source.py::test_history_cannot_move_money_between_accounts_of_same_kind` — xfail снят, тест зелёный.

Следствие для импорта 2026 (AGENT-05): исторические строки по 1020/1030/1100/1200/2010/2020/2040 обязаны нести те же аналитики объектов, что и временные остатки. Если временный остаток введён без контрагента, а история — с контрагентом, расхождение закрывается проводкой сверки в пакете замены.

### 14.2. Независимая проверка D-28 и находка D-33 (предложение номера)

Исправление координатора в `requests._mirror_reserve` (сторно оплаты восстанавливает резерв только на часть ниже утверждённой суммы) подтверждено атакующими тестами `tests/acceptance/test_agent02_d28_attacks.py`:
- сторно частичных оплат при превышении лимита;
- сторно оплаты после возврата поставщика;
- сторно возврата после оплаты сверх лимита;
- сторно оплаты из подотчёта;
- свободные средства после сторно;
- параллельное сторно двух оплат.

Новый дефект (strict xfail `test_reopen_then_storno_restores_reserve_to_unpaid`). После повторного открытия заявки резерв пересоздаётся с `initial_amount`, равным неоплаченному остатку. `treasury.restore_reservation` ограничивает восстановление этим `initial_amount`, поэтому сторно оплаты после повторного открытия не возвращает резерв: 180 вместо 300. Резерв занижен, свободные средства завышены. Где исправлять: код `requests` (AGENT-03). Если восстановлено меньше требуемого, нужен пересчёт `_reserve(req)`. Пилот не блокирует: нужны закрытие, повторное открытие и сторно подряд.

### 14.3. Курсовые разницы при погашении дебиторки в USD

`apps/treasury/tests/test_fx_receivables_agent02.py`:
- курс поступления выше (4030), ниже (6050) и равен курсу признания (строки разницы нет);
- три частичные оплаты с округлением — позиция 1200 закрыта в USD и в TJS до копейки;
- аванс USD по курсу 11 + приёмка по курсу 10 + автозачёт — 2020 и 1200 закрыты в USD и в TJS;
- идемпотентный повтор.

Загрузка курсов НБТ проверена **только на заглушке**: сайт НБТ из среды недоступен.

### 14.4. Инварианты книги — свойства (hypothesis)

`apps/ledger/tests/test_invariants_agent02.py`:
- несбалансированная проводка всегда отклоняется и ничего не пишет;
- `float` отклоняется;
- повтор с тем же ключом идемпотентен, тот же ключ с другим телом — `IdempotencyConflict`;
- закрытый месяц не принимает ни одной проводки;
- UPDATE и DELETE проведённых строк и проводок отклоняются триггером даже под владельцем БД.

### 14.5. Поиск float в денежном коде

`grep -rnE "float\(|: float|-> float|FloatField|json.dumps"` по `backend/apps` и `backend/config` (без тестов и миграций). В денежных вычислениях `float` нет. Найденное:
- `identity/permissions.py:70` — метка времени 2FA;
- `documents/scanners.py:37` — таймаут ClamAV;
- `cleanup_orphan_files.py:19` — возраст файла.

`FloatField` нет. Каждый разбор денег отклоняет `float` явно:
- `ledger/services.py:76`;
- `requests/services.py:80`;
- `receivables/services.py:46`;
- `payroll/services.py:72`;
- `loans/services.py:42`;
- `accountable/services.py:31`;
- `adjustments/services.py:61`;
- `treasury/fx.py:78`.

`json.dumps` в хешах и аудите сериализует `Decimal` строкой (`default=str`); `ledger/services.py:154` — строки через `str()`.

Наблюдение, не дефект: `ledger.services.money()` округляет ввод с тремя и более знаками (ROUND_HALF_UP), а не отклоняет его. Сериализаторы `ledger` ограничивают `decimal_places=2`. Модули, которые разбирают тело запроса сами (`requests`, `receivables` и другие), этот вопрос не проверяли. Предложение — отклонять ввод с более чем двумя знаками; это техническое ужесточение, финансовые правила оно не меняет.
