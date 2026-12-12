# Заметки по реализации T1: заявки, подотчёт, проекты, контрагенты, поступления (AGENT-03)

Основание: `CLAUDE.md` §10–11, `ACCOUNTING_RULES.md`, `WORKFLOWS.md`, `DATABASE_SCHEMA.md`. Все модели — `CompanyScopedModel` (UUID v7, `company`), деньги — `MoneyField`. Запись в книгу — только `ledger.services.post_entry`.

## 1. Порядок реализации

1. `counterparties` → 2. `projects` (проекты, договоры, этапы, бюджеты) → 3. `requests` (без оплат) + бюджетный контроль + резерв → 4. `accountable` → 5. оплаты, документы, проверка и признание расхода, возвраты, закрытие → 6. `receivables`.
Шаги 1–2 от `ledger` не зависят; шаги 3+ требуют `ledger.post_entry` и `treasury` (счета, резервы, передачи).

## 2. Модели

| Модуль | Модель | Ключевые поля |
|---|---|---|
| `counterparties` | `Customer`, `Supplier` | `name`, `tax_id?`, контакты, `default_currency`, `is_active`; уникальность `(company, lower(name))` |
| `projects` | `Project` | `code`, `name`, `customer`, `status` (`PLANNED…CANCELLED`) |
| | `Contract`, `ContractAmendment` | `number`, `amount`, `currency`, `signed_on`; допсоглашение — новая запись, договор после первой операции не правится |
| | `ContractStage` | `amount`, `stage_type`, `due_condition`, `due_days`, `due_date` |
| | `Budget` | `project`, `version`, `status` (`DRAFT/APPROVED/SUPERSEDED`), `warn_threshold_pct`, `approved_by/at`; одна `APPROVED` на проект (частичный уникальный индекс) |
| | `BudgetLine` | `budget`, `budget_item` (включая `LABOR`), `amount`, `currency` |
| | `BudgetOverrunApproval` | `payment_request`, `budget_line`, `amount`, `reason`, `approved_by` |
| `requests` | `PaymentRequest` | `number`, `initiator`, `responsible`, `project?`, `budget_item?`, `expense_category`, `supplier?`, `currency`, `requested_amount`, `approved_amount`, три оси статусов, `is_closed`, `close_mode`, `version` |
| | `PaymentRequestItem` | наименование, производитель, модель, `quantity` (20,4), `unit`, `price`, `total` |
| | `ApprovalEvent` | история согласования: действие, кто, когда, комментарий, суммы до/после |
| | `Payment` | `request`, `amount`, `currency`, `paid_from` (`money_account`), `paid_by`, `over_limit`, `journal_entry` |
| | `SupplierRefund` | `request`, `amount`, `received_by`, `must_return_to_cash`, `returned_transfer?` |
| | `RequestDocument` | ссылка на `documents.Document`, `doc_type`, `amount`, `currency`, `received_on`, `confirms_receipt`, `status` (`REGISTERED/VERIFIED/DISCREPANCY`), `verified_by/at` |
| | `DocumentAllocation` | распределение суммы документа по заявкам; `sum(allocations) ≤ document.amount` |
| | `ExpenseRecognition` | `request`, `allocation` (уникально), `amount`, `fact_date`, `journal_entry`, `offset_entry?` |
| | `RequiredDocumentRule` | категория расхода → обязательные типы документов, порог суммы |
| `accountable` | `AccountableIssue`, `AccountableReturn` | `employee`, `request?`, `amount`, `currency`, `transfer` (treasury), `report_due_on` |
| `receivables` | `CustomerReceipt` | `customer`, `contract`, `stage?`, `kind`, `amount`, `currency`, `money_account`, `journal_entry` |
| | `WorkAcceptance` | `contract`, `stage?`, `amount`, `accepted_on`, `document`, `journal_entry`, `offset_entry?` |
| | `CustomerRefund` | `receipt?`, `amount`, `reason` |

## 3. Команды (`services.py`), каждая — одна транзакция с `Idempotency-Key`

| Команда | Кто | Что делает | Вызовы чужих сервисов |
|---|---|---|---|
| `submit` / `withdraw` / `return_` / `reject` | инициатор / CEO | смена `approval_status`, запись `ApprovalEvent`, аудит | `audit` |
| `approve` | CEO | проверка бюджета (п. 4); `approved_amount`; резерв на неоплаченную утверждённую сумму; при нехватке свободных средств фонда — предупреждение, утверждение возможно с `FUTURE_FUNDING` | `treasury.services.create_reservation`, `treasury.selectors.free_funds(currency)` |
| `approve_additional` | CEO | увеличение утверждённой суммы, до-резервирование, повторная проверка бюджета | `treasury.services.adjust_reservation` |
| `pay` | кассир / назначенный бухгалтер / CEO | `Payment`; проводка **Дт 1210 / Кт деньги** (касса, банк или 1100 подотчёта); уменьшение резерва; при превышении утверждённого — `over_limit`, `OVERPAID`, предупреждение, уведомление CEO | `ledger.post_entry`, `treasury.services.consume_reservation` |
| `register_document` | бухгалтер, инициатор, кассир (по своей оплате) | `RequestDocument` + `DocumentAllocation`; проверка дубликата (хеш файла, реквизиты); проводок нет; сумма — в «документы на проверке» | `documents.services` |
| `verify_document` | CEO; бухгалтер — кроме собственных оплат (строгий вариант, вопрос 43) | `VERIFIED`: `ExpenseRecognition`, проводка **Дт расход / Кт 2010** датой `fact_date = received_on`, затем автозачёт **Дт 2010 / Кт 1210** в пределах оплаченного; закрытый период → текущий открытый с сохранением `fact_date`. `DISCREPANCY`: без проводок, блокирует закрытие | `ledger.post_entry`, `ledger.selectors.open_period_for` |
| `refund` | бухгалтер / кассир | `SupplierRefund`; Дт деньги или 1100 / Кт 1210 (либо сторно признания, если расход уже признан); сумма помечается «вернуть в кассу»; на другую закупку не используется | `ledger.post_entry` |
| `close` | бухгалтер в пределах лимита / CEO | условия: обязательные документы есть и проверены, нет расхождений, нет оплат без проверенных документов, подотчёт возвращён; бухгалтер — только если `0 < max(утверждено, оплачено, признано) ≤ accountant_self_close_limit` (сейчас лимит 0 → всегда CEO); освобождает остаток резерва | `treasury.services.release_reservation`, `core.selectors.setting` |
| `cancel` | CEO; инициатор до утверждения | запрет при невозвращённых суммах; освобождение резерва | `treasury.services.release_reservation` |
| `accountable.issue` / `confirm_receipt` / `return_` | кассир ↔ сотрудник | передача `OFFICE_CASH ↔ ACCOUNTABLE` через 1040 с подтверждением получателя | `treasury.services.create_transfer`, `confirm_transfer` |
| `receivables.register_receipt` | CEO | Дт деньги (наличные — только 1005) / Кт 2020 | `ledger.post_entry` |
| `receivables.accept_work` | CEO | Дт 1200 / Кт 4010; автозачёт Дт 2020 / Кт 1200 в пределах аванса по договору | `ledger.post_entry` |

Момент уменьшения резерва (вопрос 13 открыт) вынесен в одну функцию `requests.services._reservation_consumed(request)`; сейчас — при оплате, по букве ТЗ п. 12.

## 4. Бюджетный контроль (решение №28)

- Занятость заявки: `max(approved, paid_net, recognized_net)`; `paid_net` = оплаты − возвраты; `recognized_net` = признания − сторно. Отменённая/закрытая: `max(paid_net, recognized_net)`.
- Занятость строки бюджета = сумма по заявкам проекта и статьи (в валюте бюджета; пересчёт по курсу операции).
- При `approve`: `занято + новая заявка > лимит строки` → отказ `budget_overrun`, если нет `allow_budget_overrun` от CEO с причиной (создаётся `BudgetOverrunApproval`). Порог `warn_threshold_pct` → предупреждение в ответе и уведомление.
- Заявка с проектом без утверждённого бюджета → отказ `budget_not_approved` (кроме заявок без проекта — административные).

## 5. Порядок блокировок (`CLAUDE.md` §1.5)

`payment_request` → `budget` (строка `Budget` проекта) → `money_account` (по возрастанию id) → `reservation`. Все команды п. 3 начинают с `select_for_update()` заявки.

## 6. Права (серверные, `policies.py`)

- `REQUESTER`, `CHIEF_ENGINEER` — только свои заявки; `ACCOUNTANT` — свои и назначенные; `CASHIER` — утверждённые заявки, назначенные его кассе; `CEO` — все. Чужой объект → `404`.
- Агрегаты фонда, общие остатки, поступления заказчиков, приёмки работ — только CEO. Сообщение «недостаточно средств» не раскрывает сумму.
- Счета 1005 и 1010 не появляются в выборе «оплачено из» ни для кого, кроме CEO.

## 7. Тесты (pytest, собственные; независимые — AGENT-05)

1. Жизненный цикл: черновик → отправка → утверждение → резерв; возврат на доработку; отклонение; отмена с освобождением резерва.
2. Частичные оплаты 10 000 + 12 000 + 8 000 из 30 000; показатели после каждого шага.
3. Оплата без документа: расход 0, сальдо 1210 = оплате; документ зарегистрирован — расход всё ещё 0; документ проверен — расход признан, автозачёт.
4. Документ проверен без оплаты: расход и 2010; последующая оплата гасит 2010 без повторного расхода.
5. `fact_date` в закрытом периоде → проводка в открытом, `fact_date` сохранён.
6. Превышение утверждённой суммы: `OVERPAID`, `over_limit`, закрытие запрещено.
7. Повторная оплата с тем же ключом идемпотентности — одна проводка; повторная накладная — отказ по дубликату.
8. Один документ на две заявки: сумма распределений ≤ суммы документа.
9. Закрытие без документов запрещено; закрытие бухгалтером при лимите 0 запрещено; при лимите 5 000 — граница 5 000,00 / 5 000,01.
10. Бюджет: порог предупреждения; превышение без разрешения — отказ; с разрешением — запись решения; занятость после возврата и после сторно; заявка `LABOR`.
11. Подотчёт: выдача через 1040, подтверждение, оплата из подотчёта, возврат поставщика → обязателен возврат кассиру.
12. Поступление наличных на 1005; аванс 2020; приёмка работ и автозачёт; возврат заказчику.
13. Права: бухгалтер не видит чужие заявки (404), заявитель не видит оплаты чужих, кассир не видит домашнюю кассу в ответах, бухгалтер не может проверить документ по собственной оплате.
14. Конкурентность: две одновременные оплаты одной заявки не превышают лимит без флага; два одновременных утверждения не превышают бюджет.
15. Баланс: после каждого сценария сумма дебетов = сумме кредитов, остатки денежных счетов ≥ 0.

## 8. Как реализовано (STAGE 1, по факту кода)

- **Итоги заявки** хранятся в строке `payment_request` и меняются только под её блокировкой: `paid_total`, `refunded_total`, `recognized_total`, `offset_total` и эквиваленты в TJS. Сальдо 1210 = оплачено − возвращено − зачтено; сальдо 2010 = признано − зачтено. Расчёт не зависит от роли читающего (книга для не-CEO скрывает конфиденциальные строки).
- **Оплата** — всегда Дт 1210 (`treasury.pay_from_account`), затем автозачёт `SUP_OFFSET`. Резерв уменьшается при прямой оплате; при оплате из подотчёта — нет (уменьшен при выдаче).
- **Сверх утверждённого**: отказ `exceeds_approved_amount`; фактическая оплата вне платформы — `performed_outside_platform` + причина → флаг `over_limit`, `OVERPAID`, запись в аудит; закрытие — после `approve-additional`.
- **Документ**: реквизиты (`requests_document`) + распределение на заявку (`requests_document_allocation`, статус проверки на распределении). Признак `confirms_receipt` задаётся при регистрации: чек может быть только подтверждением оплаты, если получение подтверждает накладная или акт. Файл — в модуле `documents` (ссылка `document_id`, пока необязательная).
- **Проверка** (`VERIFIED`) признаёт расход: Дт 5010 / 5020 (`LABOR`) / 6010 / 1500 — Кт 2010, `fact_date = received_on`, дата проводки — `ledger.selectors.posting_date_for`. Часть, покрытая авансом, признаётся по стоимости аванса; неоплаченная — по курсу на дату факта.
- **Строгие правила до решения директора**: документы по заявкам с собственными оплатами бухгалтера проверяет CEO (вопрос 43); признание сверх max(утверждено, оплачено) запрещено; закрытие с непогашенным долгом 2010 запрещено; возврат поставщика — только в пределах аванса.
- **Подотчёт**: деньги выдаются по конкретной заявке ответственному; оплатить из подотчёта можно только в пределах выданного по этой заявке; возврат поставщика бухгалтеру (`SUP_REFUND_ACC`) на оплаты не расходуется и блокирует закрытие до сдачи кассиру.
- **Поступления**: наличные — только на `CEO_ON_HAND` (1005), безналичные — на `BANK`; поступление сначала гасит 1200 по договору, остаток — аванс 2020; приёмка — Дт 1200 / Кт 4010 и автозачёт аванса в той же транзакции. Строки модуля закрыты для не-CEO политикой RLS.

## 9. Маршруты API для frontend (по факту кода, префикс `/api/v1`)

Все командные POST требуют заголовок `Idempotency-Key`. Суммы — строки с двумя знаками. Закрытое для роли — 404.

| Маршрут | Метод | Кто | Назначение |
|---|---|---|---|
| `/payment-requests` | GET, POST | все роли (видимость по роли) | список (фильтры `approval_status`, `payment_status`, `document_status`, `project_id`), создание |
| `/payment-requests/{id}` | GET, PATCH | видящие заявку; правка — автор черновика | карточка с `totals`, `items`, `history` |
| `/payment-requests/{id}/submit` · `withdraw` | POST | автор | отправка, отзыв |
| `/payment-requests/{id}/return` · `reject` · `approve` · `approve-additional` · `assign` | POST | CEO | решение; `approve`: `approved_amount`, `allow_unfunded`, `allow_budget_overrun`, `overrun_reason`, `responsible_id`; `assign`: `responsible_id` |
| `/payment-requests/{id}/cancel` | POST | CEO, автор до оплаты | отмена |
| `/payment-requests/{id}/close-check` | GET | CEO, ACCOUNTANT | что мешает закрытию |
| `/payment-requests/{id}/close` | POST | CEO; бухгалтер в пределах лимита | закрытие |
| `/payment-requests/{id}/print` | GET | видящие заявку | печатная форма (HTML) |
| `/payment-requests/{id}/payments` | GET, POST | GET — видящие; POST — CEO, CASHIER, ACCOUNTANT | оплата: `source_money_account_id`, `amount`, `paid_on`, `performed_outside_platform`, `violation_reason`, `confirm_not_duplicate` |
| `/payment-requests/{id}/supplier-refunds` | GET, POST | как оплаты | возврат поставщика: `money_account_id`, `amount` |
| `/payment-requests/{id}/documents` | GET, POST | видящие; POST — автор, ответственный, CEO, кассир-плательщик | регистрация документа: `file_ids` (обязательно; файлы заранее загружаются `POST /documents/files`), `doc_type`, `number`, `document_date`, `amount`, `document_amount`, `received_on`, `confirms_receipt`; либо `source_document_id` + `amount` для распределения уже зарегистрированного |
| `/payment-requests/{id}/documents/{doc}/verify` | POST | CEO; бухгалтер — кроме заявок, которые оплачивал сам | `result`: `VERIFIED` (признаёт расход) или `DISCREPANCY`; `received_on`, `comment` |
| `/payment-requests/{id}/documents/{doc}/reject` | POST | CEO; бухгалтер — до проверки | `reason` |
| `/payment-requests/{id}/expense-recognitions` | GET | CEO, CASHIER, ACCOUNTANT | признанные расходы |
| `/accountable/balances` | GET | CEO — все; сотрудник — своё | остатки подотчёта |
| `/accountable/employees/{id}` | GET | CEO, сам сотрудник | карточка сотрудника |
| `/accountable/issues` | GET, POST | POST — CEO, CASHIER | выдача: `payment_request_id`, `from_account_id`, `amount`, `purpose`, `report_due_date` |
| `/accountable/issues/{id}/send` · `confirm-receipt` · `cancel` | POST | кассир / получатель / создавший | движение выдачи |
| `/accountable/returns` | GET, POST | сотрудник | сдача остатка кассиру: `payment_request_id`, `amount`, `to_account_id` |
| `/accountable/returns/{id}/confirm-receipt` | POST | кассир-получатель | подтверждение |
| `/customer-receipts`, `/customer-receipts/{id}` | GET, POST | только CEO | поступление от заказчика |
| `/work-acceptances`, `/work-acceptances/{id}` | GET, POST | только CEO | приёмка работ (выручка 4010, автозачёт аванса) |
| `/customer-refunds` | GET, POST | только CEO | возврат аванса заказчику |
| `/receivables` | GET | только CEO | дебиторка по договорам |

Файлы документа: `allocation.files[] = {id, name, size, mime}`; содержимое — `GET /documents/files/{id}/content`
(права = права на заявку).

## 10. Изменения второго пакета (после слияния `documents` и `adjustments`)

- Документ заявки — настоящий `documents.Document`: контрольную сумму считает хранилище, клиентские `file_sha256` и
  `document_id` не принимаются; остаток документа удерживает `documents.allocate` (блокировка + триггер БД).
- Проверка документа отмечает его проверенным в хранилище (файлы закрепляются); отклонение освобождает сумму.
- Статус выдачи и возврата подотчёта подтягивается из передачи казначейства перед любым расчётом и показом.
- Утверждения по проекту без строки бюджета идут по очереди (блокируется бюджет, без бюджета — проект).
- Идемпотентность создания в `projects` устойчива к одновременному повтору (D-06); команды статуса проекта и
  утверждение бюджета хранят ключ в общем хранилище `core.idempotency` (D-07); сервисы отвечают 404 (D-08).
- Закрытие периода: модуль заявок добавляет пункты чек-листа (расхождения документов блокируют; оплаты сверх
  лимита, незакрытые заявки, документы на проверке, сальдо 1210 и 2010 показываются как переходящие).
- Проводки заявок закрыты для общего сторно корректировкой: сторно признанного расхода и оплаты требует команды в
  модуле заявок (не сделано — см. отчёт).

## 11. Изменения третьего пакета (исправление операций заявки, повторное открытие, просрочка)

### 11.1. Исправление оплаты, возврата поставщика и признанного расхода
- Строки `Payment`, `SupplierRefund`, `ExpenseRecognition` неизменяемы на уровне БД, поэтому сторно хранится отдельной
  строкой `requests_operation_reversal` (`OperationReversal`: вид, исходная операция, исходная и сторнирующая проводки,
  снятый зачёт, корректировка, причина, кто сторнировал). «Действующие» операции — `selectors.active_payments /
  active_refunds / active_recognitions`.
- Допустимо только чистое сторно (`REVERSAL`) по корректировке, утверждённой CEO; верная операция затем вводится
  обычной командой. Замена проводки (`CORRECTION`) для операций заявки отклоняется (`not_reversible`).
- `services.on_entry_reversed(entry, reversal, adjustment_id, reason)` в той же транзакции: снимает зачёт, которому не на
  что опираться (проводка `CORRECTION` Дт 1210 / Кт 2010 с курсовой разницей), уменьшает «оплачено»/«признано»/сальдо
  1210 и 2010, повторно зачитывает остаток, зеркально меняет резерв (сторно оплаты из фонда — восстановление; сторно
  возврата в фонд — уменьшение; оплата из подотчёта резерв не трогает: деньги снова числятся за сотрудником и блокируют
  закрытие до отчёта или сдачи в кассу), пересчитывает `has_over_limit` и статусы осей; занятость бюджета считается из
  этих же показателей. Сторно признания освобождает сумму документа в хранилище; распределение получает `REJECTED`.
- Запреты: закрытая заявка (`request_closed` — сначала `reopen`), неутверждённая, уже сторнированная операция, сторно
  оплаты, после которого возвраты превысят оплаты (`refunds_exceed_payments`), отдельное сторно зачёта.
- **Подключение к `adjustments` (ждёт AGENT-02).** Хука `adjustments.hooks.register_reversal_handler` в интеграционной
  ветке нет, поэтому `ledger.hooks.register_reversal_guard(selectors.reversal_guard)` оставлен и блокирует сторно
  проводок заявки через `/adjustments`. Сейчас сторно выполняется только сервисом
  `requests.services.reverse_operation(request_id, kind=, operation_id=, adjustment_id=, reason=)` (CEO, без маршрута API).
  Когда хук появится, в `apps/requests/apps.py::ready` нужно: (1) зарегистрировать «перед сторно» →
  `services.before_entry_reversal(entry, adjustment)` (блокировка `payment_request` первой по канону и проверки);
  (2) «после сторно» → `services.after_entry_reversal(entry, reversal, adjustment)`; (3) выставить
  `selectors.reversal_handler_connected = True` (защита останется только для закрытых заявок, зачётов и прочих
  проводок заявки); (4) поправить ожидание в `test_documents_integration.py::test_period_close_checklist_and_reversal_guard`.

### 11.2. Новые команды и поля (для AGENT-04)
| Маршрут | Кто | Тело | Примечание |
|---|---|---|---|
| `POST /payment-requests/{id}/reopen` | CEO | `reason` (обяз.) | повторное открытие закрытой заявки; резерв пересчитывается, при нехватке свободных средств — предупреждение `free_funds_insufficient_future_funding` |
| `POST /payment-requests/{id}/request-additional-approval` | ответственный/бухгалтер | `new_amount`, `reason` | запрос разрешения CEO на превышение утверждённой суммы (ТЗ §13); утверждает CEO существующей `approve-additional` |
| `POST /payment-requests/{id}/decline-additional` | CEO | `reason` | отказ в превышении |
| `POST /payment-requests/{id}/submit-for-verification` | заявитель/ответственный | — | отметка «документы переданы на проверку» |
| `GET /payment-requests?awaiting=additional_approval\|verification` | по видимости | — | фильтр списка |
| `GET /receivables?overdue=true` | CEO | — | только договоры с просрочкой |

Новые поля ответа заявки: `additional_approval_request` (`amount`, `reason`, `requested_by`, `requested_at` или `null`),
`verification_requested_at`; в оплатах, возвратах и признаниях — `is_reversed`; в распределении документа —
`recognition_reversed`. В отчёте дебиторки по договору: `overdue`, `receivable_not_due`,
`receivable_due_date_undefined`, `oldest_overdue_due_date`, `days_overdue`.

### 11.3. Просрочка дебиторки (ТЗ §19)
Просрочена только стоимость **принятых** работ, срок оплаты которых (срок этапа договора) прошёл, за вычетом зачтённых
авансов и оплат (погашения относятся на приёмки в порядке сроков). Приёмка без этапа — «срок не определён», просрочкой
не считается (строгий вариант, вопрос директору). Неоплаченный остаток договора без приёмки задолженностью не является.

### 11.4. Прочее
- Возврат аванса заказчику идёт через `treasury.pay_out_from_account` (`CUST_REFUND_ADV`), в том числе в валюте —
  2020 списывается по учётной стоимости аванса.
- Подотчёт следует за передачами через `treasury.hooks.register_transfer_listener` и `treasury.selectors.transfer_states`.
- Аудит: каждая команда заявок и подотчёта пишет событие; проверка — `apps/requests/tests/test_audit_coverage.py`.
- Известное ограничение: если заявка открыта повторно и активного резерва нет (утверждённая сумма уже израсходована),
  последующий возврат поставщика в кассу резерв не создаёт — резерв создаёт только CEO (правило treasury).

## 12. Пакет 4: исправление операций заявки через корректировки

- Обработчик заявок подключён к `adjustments.hooks.register_reversal_handler("payment_request", before=…, after=…)` (`apps/requests/apps.py`). Утверждение корректировки директором проводит сторно и в той же транзакции пересчитывает заявку: оплачено, признано, сальдо 1210/2010, зачёт, резерв, статусы осей, занятость бюджета. Ошибка пересчёта откатывает сторно и утверждение.
- Новый маршрут: `POST /payment-requests/{id}/corrections` — тело `{kind: PAYMENT|REFUND|RECOGNITION, operation_id, reason}`, заголовок `Idempotency-Key`; ответ 201 `{adjustment_id, number, status}`. Роли: CEO, бухгалтер, кассир; не-директор — только по операциям, которые провёл сам (правило `adjustments`), чужая операция — 404. Номер проводки не-директору не раскрывается: сервер находит её по операции заявки. Далее — обычные `/adjustments/{id}/approve|reject` (только CEO, step-up).
- Закрытая заявка: запрос отклоняется (`409 request_closed`) до `reopen`; если заявку закрыли после запроса — отклоняется утверждение.
- Запрет `register_reversal_guard` оставлен в суженном виде: зачёт аванса отдельно не сторнируется; закрытая заявка; проводка операции заявки без `source_type="payment_request"`.
- **Ограничение (нужен AGENT-02):** возврат поставщика проводится через `treasury.receive_to_account`, у которого нет параметров `source_type/source_id`, поэтому проводка возврата не несёт `source_type` заявки и обработчик по ней не был бы вызван. Сторно возврата поставщика через `/adjustments` поэтому закрыто (запрос отклоняется); сервис `requests.services.reverse_operation` для возврата работает, но маршрута не имеет. После добавления параметров в `receive_to_account` достаточно передать их в `services.refund` — тест `test_recognized_expense_and_supplier_refund_corrected` фиксирует текущее поведение. То же относится к оплате из подотчёта, если её проводка не несёт `source_type` заявки.
- Замена проводки (`CORRECTION`) по операции заявки отклоняется: только сторно и повторный ввод.
- Чтение хранилища: контроль дубликатов — `documents.selectors.content_registered`, файлы документа в ответах — `documents.selectors.files_of_document`. Модели `documents.Document` читаются напрямую только там, где экземпляр передаётся в сервисы записи (`mark_verified`, `mark_rejected`, `allocate`, `deallocate`).
- Номера заявок — отдельный нумератор `payment_request`; конфиденциальные оплаты и операции директора его не расходуют (тест `test_request_numbers_do_not_reveal_hidden_operations`). У оплат, возвратов и признаний собственных номеров нет. Поступления и приёмки нумеруются отдельно и видны только директору.
- Аудит: `request.correction_requested`; отказ в закрытии `request.close_refused` закреплён тестом через API.

## 13. Пакет 5, часть А: возврат поставщика через корректировки, подотчёт, сверка с матрицей

- Возврат поставщика (`requests.services.refund`) передаёт в `treasury.receive_to_account` `source_type="payment_request"`, `source_id=<заявка>`. Сторно возврата открыто тем же путём, что оплата и признание: `POST /payment-requests/{id}/corrections` (`kind=REFUND`) → утверждение CEO `POST /adjustments/{id}/approve`. После сторно: «возвращено» уменьшается, аванс 1210 и «оплачено» восстанавливаются, деньги уходят из кассы. Возвраты, проведённые до этого изменения (без метки источника), общим сторно по-прежнему не исправляются.
- Оплата из подотчёта исправляется тем же путём (тест `test_payment_from_accountable_corrected_through_adjustments_api`): деньги возвращаются на подотчёт сотрудника.
- `accountable_issue.from_account_id`: выдача возможна только из офисной кассы (`invalid_source` для 1005/1010), возврат на 1005/1010 для сотрудника — 404. Под ролью сотрудника прямым SQL идентификаторы счетов 1005/1010 в таблицах подотчёта не встречаются (тест `test_employee_cannot_learn_confidential_account_ids_from_accountable_rows`). Скрытая сторона не потребовалась.
- Расхождение (а) `CUST_PAYMENT` с превышением над дебиторкой: в коде две связанные проводки (`CUST_PAYMENT` на 1200 и `CUST_ADVANCE` на 2020), в матрице — одна проводка со строкой на 2020. Счета и суммы совпадают. Свести к одной проводке можно только доработкой `treasury.receive_to_account` (сейчас одна кредитовая строка) — передано AGENT-02; код `receivables` не менялся.
- Расхождение (б): предложение строки для матрицы — см. отчёт агента (операция `CORRECTION`, Дт 1210 / Кт 2010, снятие зачёта аванса при сторно).
