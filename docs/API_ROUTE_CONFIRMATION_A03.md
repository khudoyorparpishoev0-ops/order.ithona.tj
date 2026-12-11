# Подтверждение маршрутов API владельцем модулей (AGENT-03)

Дата: 11.12.2026 · Основание: `API_SPECIFICATION.md` (v0.2), решения директора `CLAUDE.md` §10, передача `requests` и `accountable` AGENT-03 (§10.1).
Файл контракта не изменялся: изменения ниже вносит его владелец (AGENT-04), утверждает ORCHESTRATOR.

Итог: **подтверждено без изменений — 43 строки контракта; требуют изменения — 9**.

## 1. Требуют изменения

| № | Маршрут / место | Что изменить | Основание |
|---|---|---|---|
| 1 | `POST /payment-requests/{id}/recognize-expense` (§8.2, §8.4) | Убрать как самостоятельную команду. Расход признаётся автоматически внутри проверки документа. Отдельное признание без документа не утверждено (вопрос 38) — не публикуется | Решение №37 |
| 2 | `POST /payment-requests/{id}/verify` | Сделать проверку **по документу**: `POST /payment-requests/{id}/documents/{doc_id}/verify` с телом `result` (`VERIFIED` / `DISCREPANCY`), `received_on`, `comment`. `VERIFIED` в той же транзакции создаёт признание расхода. Проверка на уровне заявки не позволяет частичное документальное подтверждение | №37, ТЗ п. 13–14 |
| 3 | §8.4, закрытый период → `409 period_closed` | Вместо отказа: проводка в текущем открытом периоде, `fact_date` = `received_on` сохраняется; в ответе `warnings: posted_in_current_period` | №37 |
| 4 | `approve`: поле `funding_source?` (счёт/валюта) | Только валюта фонда; счёт при утверждении не указывается. `assign` (касса оплаты) остаётся отдельной командой и резерв не привязывает | №6 |
| 5 | Агрегаты заявки (§8.1) | Добавить `documents_pending_verification` (сумма зарегистрированных непроверенных документов). `paid_without_documents` описать как «оплачено без **проверенных** документов» (сальдо 1210). `expense_recognized` — только по проверенным. Тождество остаётся | №37 |
| 6 | `budget_item` (§8, §11) | Добавить `LABOR` в перечень | №8 |
| 7 | `verify`: роли | До решения вопроса 43 — строгий вариант: бухгалтер не проверяет документы по оплатам, которые провёл сам (`403`→по правилам контракта `404`/`422 self_verification_forbidden`); проверяет CEO | вопрос 43 открыт |
| 8 | `can_self_close`, `close` | Указать: начальное значение `accountant_self_close_limit` = 0, т. е. `can_self_close` всегда `false`, пока директор не изменит настройку | №7 |
| 9 | Заголовки §8 и §9 | Владелец backend — AGENT-03 (сейчас указан AGENT-02) | §10.1 |

## 2. Подтверждено без изменений

| Модуль | Маршруты |
|---|---|
| `requests` | `GET/POST /payment-requests`; `GET/PATCH/DELETE /payment-requests/{id}` (правка и удаление только черновика); `/timeline`; `/print`; `/items[/{item_id}]`; команды `submit`, `withdraw`, `return`, `reject`, `cancel`, `request-additional-approval`, `approve-additional`, `assign`, `payments`, `supplier-refunds`, `submit-for-verification`, `resolve-discrepancy`, `close-check`, `close`, `reopen`; `GET /payment-requests/{id}/payments`; `GET /payments/{id}`; `GET /payment-requests/{id}/expense-recognitions`; `GET /expense-recognition/summary` |
| `accountable` | `GET /accountable/balances`; `GET /accountable/employees/{id}`; `…/operations`; `POST /accountable/issues`; `…/issues/{id}/confirm-receipt`; `POST /accountable/returns`; `…/returns/{id}/confirm-receipt`; `GET /accountable/overdue` |
| `projects` | `GET/POST /projects`; `PATCH /projects/{id}`; `GET /projects/{id}`; `/finance`; команды статуса `activate`, `suspend`, `resume`, `complete`, `cancel`; `GET/POST /projects/{id}/contracts[/{cid}]`; `PATCH …/contracts/{cid}` только до первой операции; `GET/POST /contracts/{cid}/amendments`; `GET/POST/PATCH /contracts/{cid}/stages[/{sid}]`; `GET /projects/{id}/budget`; `POST …/budget/versions`; `POST …/versions/{vid}/approve` |
| `counterparties` | `GET/POST /customers`, `PATCH /customers/{id}` (CEO); `GET/POST /suppliers`; `PATCH /suppliers/{id}` (CEO — строгий вариант, вопрос 35); `GET /suppliers/{id}/statement`; `deactivate` |
| `receivables` | `GET /customer-receipts[/{id}]`; `POST /customer-receipts` (наличные — только на счёт вида `CEO_ON_HAND`, строгий вариант вопроса 36); `POST /customer-refunds`; `GET/POST /work-acceptances` (только CEO, автозачёт аванса); `POST /customer-advances/{id}/offset` (исключения); `GET /receivables`; `GET /receivables/aging`; `/expected-receipts` |

## 3. Замечания к объёму T1

- `GET/POST /project-funding-allocations` — T2 (межпроектное финансирование), в T1 не реализуется.
- `/expected-receipts` — T2 (платёжный календарь).
- `reopen` закрытой заявки и `GET /receivables/aging` — T1, но после основных команд.
- `/print` (PDF заявки) в T1 — простая печатная HTML-форма; PDF — вместе с модулем отчётов.
