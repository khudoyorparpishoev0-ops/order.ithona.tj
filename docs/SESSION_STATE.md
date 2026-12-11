# Состояние сессии

Собрано автоматически (`tools/session_state.py`): 11.12.2026 20:41 UTC.

- **Этап:** STAGE 1 — разработка T1
- **Координатор сейчас:** Волна кода 1: приняты проекты и бюджеты (на проверке прав); ждём ledger/treasury и 2FA
- **Интеграционная ветка:** `develop` = рабочая ветка сессии `claude/magical-pasteur-brkj49`, HEAD `29e6c1d`
- **Незакоммиченное в интеграционном каталоге:** 4 файлов

## Агенты

| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |
|---|---|---|---|---|---|---|---|
| AGENT-01 | `agent/01-architecture-security` | `bd713df` | 1 | None | — | A1-03: реализовать второй фактор (TOTP) и управление пользователями | {'command': 'cd backend && TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q', 'result': '33 passed', 'ruff': 'All checks passed!', 'makemigrations_check': 'No changes detected'} |
| AGENT-02 | `agent/02-financial-core` | `7ae4b67` | 1 | A2-02 treasury (счета, передачи через 1040, резервы, обмен, сверка, API) | — | Реализовать backend/apps/treasury по LEDGER_IMPLEMENTATION_NOTES §3; хук остатков регистрируется через apps.ledger.hooks.register_money_hook | TEST_DB_SUFFIX=a02 pytest -q apps/ledger → 42 passed; ruff check apps/ledger → All checks passed! |
| AGENT-03 | `agent/03-business-finance` | `95b5a76` | 0 | None | ['A3-01 counterparties', 'A3-05a expenses', 'A3-02 projects/contracts/budgets', 'A3-02b budget control (base)'] | A3-03 requests after ledger/treasury services land | — |
| AGENT-04 | `agent/04-frontend` | `81d23e3` | 1 | нет — задание STAGE 1 (Design Track + каркас frontend) выполнено | Каркас frontend: Next.js App Router, три языка, темы, компоненты, клиент API, вход с 2FA, оболочки пяти ролей, серверная защита маршрутов, mock-API, unit и e2e тесты | После слияния backend-авторизации: прогнать e2e против реального API вместо mock, затем реализовать P-010…P-014 (панели ролей) и заявки (P-040…P-046) | {'build': 'next build 15.5.29 — успешно, 6 маршрутов, все динамические', 'lint': 'No ESLint warnings or errors', 'typecheck': 'tsc --noEmit — без ошибок', 'unit': 'vitest: 6 файлов, 54 теста — все пройдены', 'e2e': 'playwright (chromium): 22 теста — все пройдены'} |
| AGENT-05 | `agent/05-ai-audit-qa` | `758c341` | 0 | None | A5-01 (инфраструктура tests/, контрактные тесты ledger — пропускаются до реализации), начало A5-03 (RLS, аудит, курсы, вход, deny-by-default, каркас матрицы RBAC), начало A5-10 (учения восстановления на уровне PostgreSQL) | После слияния apps.ledger: cd backend && TEST_DB_SUFFIX=a05 /home/user/.venvs/fin/bin/pytest -q ../tests/financial — убедиться, что тесты перестали пропускаться, и разобрать расхождения с контрактом | 12.12.2026 01:34: 59 passed, 3 skipped, 1 xfailed in 14.34s (pytest -q ../tests); тесты AGENT-01: 33 passed; 0 из 72 сценариев закрыто полностью, T-33/T-36/T-39 частично |

## Задачи в работе и на проверке

- D-01 · Финальные документы Design Track; утверждение промпта и фирменных цветов директором — В работе
- S1-SYNC · Синхронизация модели, проводок, БД, API и прав с утверждёнными решениями — В работе
- A3-01 · counterparties: заказчики, поставщики — Сдано агентом, ждёт проверки
- A3-02 · projects: проекты, договоры, этапы — Сдано агентом, ждёт проверки
- A3-02b · Бюджеты проектов и бюджетный контроль: лимиты при утверждении заявки, порог, превышение — В работе
- A3-05a · expenses: категории расходов — Сдано агентом, ждёт проверки
- A5-01 · Тестовая инфраструктура, property-тесты инвариантов главной книги — В работе
- A5-03 · Security-тесты: обход прав через API, экспорт, файлы; изоляция компаний — В работе
- A5-10 · Учения по восстановлению из резервной копии — В работе

## Последние коммиты интеграционной ветки

```
29e6c1d Merge branch 'agent/03-business-finance' into claude/magical-pasteur-brkj49
95b5a76 AGENT-03 checkpoint: counterparties, expenses, projects
c6c6803 A3-02, A3-02b: projects — contracts, stages, budget versions, budget control, tests
1790b76 A3-05a: expenses — categories, required-document matrix, default seed, tests
4ce3e13 A3-01: counterparties — customers and suppliers with RLS, role-scoped API and tests
3af3be4 Integrate independent QA tests (59 passed, 3 skipped, 1 xfailed) and audit findings
410230e Merge branch 'agent/05-ai-audit-qa' into claude/magical-pasteur-brkj49
758c341 A5: реальные результаты прогона, дефекты фундамента D-01…D-05, контрольная точка
b5bd652 Integrate frontend scaffold and final design track docs (unit 54, e2e 22 passed)
b160e6c Merge branch 'agent/04-frontend' into claude/magical-pasteur-brkj49
b75c997 Frontend scaffold: Next.js app with three locales, themes, role shells, server-side route guard, API client, mock API and tests
aee5adb A5-01/A5-03/A5-10: независимые тесты фундамента, матрица RBAC, контракт ledger, учения по восстановлению
```

Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`.
