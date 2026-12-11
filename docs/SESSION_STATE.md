# Состояние сессии

Собрано автоматически (`tools/session_state.py`): 11.12.2026 21:01 UTC.

- **Этап:** STAGE 1 — разработка T1
- **Координатор сейчас:** Ledger+treasury слиты и проверены; AGENT-03 пишет requests/accountable/receivables
- **Интеграционная ветка:** `develop` = рабочая ветка сессии `claude/magical-pasteur-brkj49`, HEAD `e5fcb00`
- **Незакоммиченное в интеграционном каталоге:** 4 файлов

## Агенты

| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |
|---|---|---|---|---|---|---|---|
| AGENT-01 | `agent/01-architecture-security` | `3e393b6` | 1 | None | — | A1-06: модуль documents (защищённое хранилище и выдача по правам) | {'command': 'cd backend && TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q', 'result': '97 passed', 'ruff': 'All checks passed!', 'makemigrations_check': 'No changes detected'} |
| AGENT-02 | `agent/02-financial-core` | `0d7c4dc` | 0 | — (A2-01 и A2-02 сданы, ждут приёмки координатора) | — | После приёмки: A2-08 adjustments; AGENT-03 может вызывать treasury.services по контракту | TEST_DB_SUFFIX=a02 pytest -q apps/ledger apps/treasury → 81 passed; весь backend: 114 passed; ruff check . → All checks passed! |
| AGENT-03 | `agent/03-business-finance` | `e5fcb00` | 0 | None | ['A3-01 counterparties', 'A3-05a expenses', 'A3-02 projects/contracts/budgets', 'A3-02b budget control (base)'] | A3-03 requests after ledger/treasury services land | — |
| AGENT-04 | `agent/04-frontend` | `fa92b85` | 0 | нет — задание «контракт API v0.3 + экраны учётной записи + CSRF + общие список/форма + e2e-real» выполнено | API_SPECIFICATION v0.3 (9 изменений A03, fact_date, резерв по фонду, auth сверен с кодом); frontend: CSRF через GET /auth/csrf, экраны P-003…P-006 и вход по резервному коду, диалог step-up в API-клиенте, HTTP 404, общие DataList и ServerForm, scripts/e2e-real.sh | После слияния 2FA AGENT-01: прогнать scripts/e2e-real.sh до полной сессии, поправить расхождения форм; затем панели ролей P-010…P-014 и экраны касс/заявок | {'build': 'next build 15.5.29 — ✓ Compiled successfully, 11 маршрутов', 'lint': '✔ No ESLint warnings or errors', 'typecheck': 'tsc --noEmit — без ошибок', 'unit': 'vitest: Test Files 7 passed (7), Tests 65 passed (65)', 'e2e': 'playwright против mock-API: 30 passed', 'e2e_real': 'scripts/e2e-real.sh против Django+PostgreSQL (БД fin_e2e_a04): 8 passed, 0 failed; шаг 2FA в backend отсутствует (HTTP 404) — не проверялся', 'npm_audit_prod': 'found 0 vulnerabilities (override вложенного postcss в next до 8.5.35)'} |
| AGENT-05 | `agent/05-ai-audit-qa` | `d84c6f9` | 0 | None | A5-01 (инфраструктура tests/, контрактные тесты ledger — пропускаются до реализации), начало A5-03 (RLS, аудит, курсы, вход, deny-by-default, каркас матрицы RBAC), начало A5-10 (учения восстановления на уровне PostgreSQL) | После слияния apps.ledger: cd backend && TEST_DB_SUFFIX=a05 /home/user/.venvs/fin/bin/pytest -q ../tests/financial — убедиться, что тесты перестали пропускаться, и разобрать расхождения с контрактом | 12.12.2026 01:34: 59 passed, 3 skipped, 1 xfailed in 14.34s (pytest -q ../tests); тесты AGENT-01: 33 passed; 0 из 72 сценариев закрыто полностью, T-33/T-36/T-39 частично |

## Задачи в работе и на проверке

- D-01 · Финальные документы Design Track; утверждение промпта и фирменных цветов директором — В работе
- S1-SYNC · Синхронизация модели, проводок, БД, API и прав с утверждёнными решениями — В работе
- A1-04 · Изоляция данных (RLS), конфиденциальность 1005 / 1010 / director — В работе
- R-01 · requests: заявки, три оси статусов, утверждение CEO, резервы, частичные оплаты, возвраты — В работе
- A3-01 · counterparties: заказчики, поставщики — Сдано агентом, ждёт проверки
- A3-02 · projects: проекты, договоры, этапы — Сдано агентом, ждёт проверки
- A3-02b · Бюджеты проектов и бюджетный контроль: лимиты при утверждении заявки, порог, превышение — В работе
- A3-05a · expenses: категории расходов — Сдано агентом, ждёт проверки
- A4-02 · Вход, 2FA, оболочки пяти ролей — Сдано агентом, ждёт проверки
- A5-01 · Тестовая инфраструктура, property-тесты инвариантов главной книги — В работе
- A5-03 · Security-тесты: обход прав через API, экспорт, файлы; изоляция компаний — В работе
- A5-10 · Учения по восстановлению из резервной копии — В работе

## Последние коммиты интеграционной ветки

```
e5fcb00 Merge remote-tracking branch 'origin/agent/02-financial-core' into claude/magical-pasteur-brkj49
0d7c4dc A2-02: казначейство (treasury) — счета, передачи через 1040, резервы, обмен, сверка, API
fa92b85 Integrate frontend account screens, API contract v0.3; fix root gitignore hiding frontend/src/lib
7a9e4a5 Merge branch 'agent/04-frontend' into claude/magical-pasteur-brkj49
c5f0255 Frontend: вернуть в репозиторий src/lib (исключался корневым .gitignore)
6ff2bfa Frontend: CSRF через /auth/csrf, экраны учётной записи и 2FA, step-up, HTTP 404, общие список и форма, e2e против реального backend
7399568 Integrate 2FA, user management, sessions, CEO recovery (backend 205 passed)
ee5d607 Merge branch 'agent/01-architecture-security' into claude/magical-pasteur-brkj49
151d015 AGENT-01: schema and RBAC notes for decisions 6, 8, 37; ownership of requests/accountable; checkpoint
d84c6f9 Integrate counterparties, expenses, projects and budgets (backend 141 passed)
bd713df AGENT-01 A1-03/A1-04/A1-08: 2FA, user management, sessions, rate limiting, RLS hardening
29e6c1d Merge branch 'agent/03-business-finance' into claude/magical-pasteur-brkj49
```

Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`.
