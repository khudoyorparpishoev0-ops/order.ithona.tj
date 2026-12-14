# Concept A — сопоставление страниц T1 с API и ролями

Автоматически из `docs/ui_map_ids.json` (карта v1.2), 14.12.2026. Владелец: AGENT-04.
Назначение: при интеграции утверждённого дизайна каждая страница подключается только к перечисленным существующим маршрутам backend; новых API здесь нет. Страница без API или с пометкой «API нет» требует задачи владельца модуля до интеграции.
Права проверяет сервер (RBAC + RLS); столбец «Роли» — для навигации и макетов, не для защиты.

| ID | Маршрут | Роли | API | Статус T1 (раздел 20 карты) |
|---|---|---|---|---|
| P-001 | `/login` | аноним | `POST /auth/login` | реализовано |
| P-002 | `/login/2fa` | аноним | `POST /auth/2fa/verify` | реализовано |
| P-003 | `/setup-2fa` | CEO, CSH, ACC, ENG, REQ | `/confirm`, `POST /auth/2fa/setup` | реализовано |
| P-004 | `/change-password` | CEO, CSH, ACC, ENG, REQ | `POST /auth/password/change` | реализовано |
| P-005 | `/profile` | CEO, CSH, ACC, ENG, REQ | `GET /auth/me`, `PATCH /auth/me/preferences` | реализовано |
| P-006 | `/profile/security` | CEO, CSH, ACC, ENG, REQ | `/revoke`, `GET /auth/sessions` | реализовано |
| P-007 | `/profile/login-history` | CEO, CSH, ACC, ENG, REQ | `GET /auth/login-history` | заглушка |
| P-008 | `/profile/notifications` | CEO, CSH, ACC, ENG, REQ | `PATCH /notifications/preferences`, `POST /notifications/telegram/link` | заглушка |
| P-009 | `/locked` | CEO, CSH, ACC, ENG, REQ | `POST /auth/step-up` | заглушка |
| P-010 | `/dashboard` | CEO | `/accountable/balances`, `/adjustments`, `/cash-reconciliations`, `/payment-requests`, `/receivables`, `/transfers`, `GET /treasury/summary` | реализовано |
| P-011 | `/dashboard` | CSH | `/accountable/issues`, `/accountable/returns`, `/payment-requests`, `/transfers`, `GET /money-accounts` | реализовано |
| P-012 | `/dashboard` | ACC | `/accountable/issues`, `/payment-requests`, `GET /accountable/balances` | реализовано |
| P-013 | `/dashboard` | ENG | `/timesheets`, `GET /payment-requests` | реализовано |
| P-014 | `/dashboard` | REQ | `GET /payment-requests` | реализовано |
| P-020 | `/money` | CEO | `/money-accounts`, `GET /treasury/summary` | реализовано |
| P-021 | `/money/ceo-cash` | CEO | `/operations`, `GET /money-accounts/{id}` | реализовано |
| P-022 | `/money/home-cash` | CEO | — | реализовано |
| P-023 | `/money/office-cash` | CEO, CSH | `/operations`, `GET /money-accounts/{id}` | реализовано |
| P-024 | `/money/bank` | CEO, ACC | `GET /money-accounts` | реализовано |
| P-025 | `/money/bank/:id` | CEO, ACC | `GET /money-accounts/{id}/operations` | реализовано |
| P-026 | `/money/in-transit` | CEO | `GET /transfers?status=…` | реализовано |
| P-027 | `/transfers` | CEO, CSH, ACC, ENG, REQ | `GET /transfers` | реализовано |
| P-028 | `/transfers/:id` | CEO | `GET /transfers/{id}` | реализовано |
| P-029 | `/reconciliation` | CEO, CSH | `GET /cash-reconciliations/preview`, `POST /cash-reconciliations` | реализовано |
| P-030 | `/reconciliation/history` | CEO, CSH | `GET /cash-reconciliations` | реализовано |
| P-031 | `/fx` | CEO, CSH, ACC | `GET /fx-exchanges` | реализовано |
| P-032 | `/fx/rates` | CEO, CSH, ACC | `GET /fx-rates`, `POST /fx-rates` | реализовано |
| P-034 | `/reservations` | CEO | `/reservations/summary`, `GET /reservations` | реализовано |
| P-035 | `/money/accounts` | CEO | `POST /money-accounts` | реализовано |
| P-036 | `/money/opening-balances` | CEO | `POST /money-accounts/{id}/opening-balance` | реализовано |
| P-040 | `/requests` | CEO, CSH, ACC, ENG, REQ | `GET /payment-requests` | реализовано |
| P-041 | `/requests/new` | CEO, ACC, ENG, REQ | `/items`, `POST /payment-requests` | реализовано |
| P-042 | `/requests/:id/edit` | CEO, ACC, ENG, REQ | `PATCH /payment-requests/{id}` | реализовано |
| P-043 | `/requests/:id` | CEO | `/timeline`, `GET /payment-requests/{id}` | реализовано |
| P-044 | `/approvals` | CEO | `/adjustments`, `GET /payment-requests?approval_status=SUBMITTED` | реализовано |
| P-045 | `/requests/:id/print` | CEO | `GET /payment-requests/{id}/print` | реализовано |
| P-046 | `/payments/:id` | CEO | `GET /payments/{id}` | заглушка |
| P-047 | `/documents` | CEO, CSH, ACC, ENG, REQ | `GET /documents` | заглушка |
| P-048 | `/documents/:id` | CEO | `/allocations`, `/verify`, `GET /documents/{id}` | заглушка |
| P-049 | `/documents/verification` | CEO, ACC | `/verify`, `GET /payment-requests?document_status=COMPLETE` | реализовано |
| P-050 | `/settings/document-requirements` | CEO, ACC | `PUT /document-requirements` | реализовано |
| P-055 | `/accountable` | CEO, CSH, ACC, ENG, REQ | `/overdue`, `GET /accountable/balances` | реализовано |
| P-056 | `/accountable/me` | ACC | `/operations`, `GET /accountable/employees/{id}` | реализовано |
| P-057 | `/accountable/employees/:id` | CEO | — | реализовано |
| P-058 | `/adjustments` | CEO, CSH, ACC, ENG, REQ | `GET /adjustments` | реализовано |
| P-059 | `/adjustments/:id` | CEO | `GET /adjustments/{id}` | реализовано |
| P-060 | `/accountable/issue` | CEO, CSH | `POST /accountable/issues` | реализовано |
| P-065 | `/projects` | CEO | `GET /projects` | реализовано |
| P-066 | `/projects/:id` | CEO | `/finance`, `GET /projects/{id}` | реализовано |
| P-067 | `/projects/:id/contract` | CEO | `/contracts/{cid}/stages`, `POST /projects/{id}/contracts` | реализовано |
| P-068 | `/projects/:id/budget` | CEO | `/approve`, `/versions`, `GET /projects/{id}/budget` | реализовано |
| P-069 | `/budgets` | CEO | `GET /reports/budgets` | реализовано |
| P-070 | `/projects/new` | CEO | `POST /projects` | реализовано |
| P-075 | `/customers` | CEO | `GET /customers` | реализовано |
| P-076 | `/customers/:id` | CEO | `GET /customers/{id}` | реализовано |
| P-077 | `/receipts` | CEO | `GET /customer-receipts` | реализовано |
| P-078 | `/receipts/:id` | CEO | `GET /customer-receipts/{id}` | реализовано |
| P-079 | `/receivables` | CEO | `/receivables/aging`, `GET /receivables` | реализовано |
| P-085 | `/suppliers` | CEO, CSH, ACC, ENG, REQ | `POST /suppliers` | реализовано |
| P-086 | `/suppliers/:id` | CEO, ACC | `GET /suppliers/{id}/statement` | реализовано |
| P-110 | `/settings/expense-categories` | CEO | `POST /expense-categories` | реализовано |
| P-140 | `/periods` | CEO | `GET /periods` | реализовано |
| P-143 | `/ledger` | CEO | `GET /ledger/entries` | реализовано |
| P-144 | `/ledger/entries/:id` | CEO | `GET /ledger/entries/{id}` | реализовано |
| P-145 | `/ledger/accounts` | CEO | `/trial-balance`, `GET /ledger/accounts` | реализовано |
| P-161 | `/history-2026/import/:id` | CEO | `/import/batches/{id}/` | заглушка |
| P-180 | `/settings` | CEO | — | реализовано |
| P-181 | `/settings/company` | CEO | `GET /company` | реализовано |
| P-182 | `/settings/finance` | CEO | `PATCH /settings` | реализовано |
| P-183 | `/settings/users` | CEO | `POST /users` | реализовано |
| P-184 | `/settings/users/:id` | CEO | `/users/{id}/` | реализовано |
| P-185 | `/settings/currencies` | CEO | `/activate`, `GET /currencies` | реализовано |
| P-186 | `/audit` | CEO | `GET /audit/events`, `POST /audit/verify-integrity` | реализовано |
| P-187 | `/audit/security` | CEO | `GET /audit/security-events` | реализовано |
| P-188 | `/settings/backups` | CEO | — | реализовано |
| P-900 | `/notifications` | CEO, CSH, ACC, ENG, REQ | `GET /notifications` | реализовано |
| P-901 | `/search` | CEO, CSH, ACC, ENG, REQ | `GET /search` | заглушка |
| P-903 | `/404` | CEO, CSH, ACC, ENG, REQ | — | реализовано |
| P-904 | `/error` | CEO, CSH, ACC, ENG, REQ | — | реализовано |

Итого страниц T1: 79. Роли: CEO, CSH (кассир), ACC (бухгалтер), ENG (главный инженер), REQ (заявитель).
