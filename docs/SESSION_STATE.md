# Состояние сессии

Собрано автоматически (`tools/session_state.py`): 11.12.2026 21:18 UTC.

- **Этап:** STAGE 1 — разработка T1
- **Координатор сейчас:** Приняты ledger, treasury, справочники, проекты, вход frontend; 5 агентов в работе (волна 2)
- **Интеграционная ветка:** `develop` = рабочая ветка сессии `claude/magical-pasteur-brkj49`, HEAD `cee35bd`
- **Незакоммиченное в интеграционном каталоге:** 4 файлов

## Агенты

| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |
|---|---|---|---|---|---|---|---|
| AGENT-01 | `agent/01-architecture-security` | `d08e047` | 2 | None | — | A1-06: модуль documents (защищённое хранилище и выдача по правам) | {'command': 'cd backend && TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q', 'result': '97 passed', 'ruff': 'All checks passed!', 'makemigrations_check': 'No changes detected'} |
| AGENT-02 | `agent/02-financial-core` | `2ce63b9` | 0 | — (A2-01 и A2-02 сданы, ждут приёмки координатора) | — | После приёмки: A2-08 adjustments; AGENT-03 может вызывать treasury.services по контракту | TEST_DB_SUFFIX=a02 pytest -q apps/ledger apps/treasury → 81 passed; весь backend: 114 passed; ruff check . → All checks passed! |
| AGENT-03 | `agent/03-business-finance` | `1d72979` | 1 | None | ['A3-01 counterparties', 'A3-05a expenses', 'A3-02 projects/contracts/budgets', 'A3-02b budget control (base)'] | A3-03 requests after ledger/treasury services land | — |
| AGENT-04 | `agent/04-frontend` | `2ce63b9` | 0 | нет — задание «frontend на фактическом API identity + e2e-real с 2FA + пользователи + справочники/проекты/бюджеты» выполнено | Клиент приведён к коду backend/apps/identity/api (вход, временный пароль, привязка и проверка 2FA, резервные коды, step-up, сессии); экран пользователей P-183; поставщики P-085, заказчики P-075, проекты P-065/066/070, договор и этапы P-067, бюджет P-068, контроль бюджетов P-069; словарь интерфейса по ролям; API_SPECIFICATION v0.4 (§2, §11, §12 по коду) | Панели ролей P-010…P-014 и экраны касс/заявок по мере готовности API; карточки P-086/P-076/P-184 | {'build': 'next build 15.5.29 — ✓ Compiled successfully', 'lint': '✔ No ESLint warnings or errors', 'typecheck': 'tsc --noEmit — без ошибок', 'unit': 'vitest: Test Files 8 passed (8), Tests 75 passed (75)', 'e2e': 'playwright против mock-API: 33 passed', 'e2e_real': 'scripts/e2e-real.sh против Django+PostgreSQL (БД fin_e2e_a04, MFA_FRESH_SECONDS=15): e2e-real: 19 passed, 0 failed', 'npm_audit_prod': 'см. предыдущую сдачу: 0 (зависимости не менялись)'} |
| AGENT-05 | `agent/05-ai-audit-qa` | `2ce63b9` | 0 | None | Независимая приёмка модулей AGENT-03 (counterparties, expenses, projects): матрица RBAC для 38 новых пар маршрут×метод, тесты конфиденциальности, бюджетного контроля, параллельности; регистрация маркеров для совместного запуска | После слияния apps.ledger/treasury/requests: пополнить rbac_matrix.py (страж укажет недостающие маршруты), снять пропуск с tests/financial/test_ledger_invariants.py, проверить занятость бюджета по решению №28 на настоящих заявках; после исправления D-06 снять xfail | 12.12.2026 02:11: 371 passed, 3 skipped, 2 xfailed in 211.42s (pytest -q ../tests); совместно с backend: 512 passed, 3 skipped, 2 xfailed; 0 из 72 сценариев закрыто полностью, T-10/T-33/T-36/T-39 частично |

## Задачи в работе и на проверке

- D-01 · Финальные документы Design Track; утверждение промпта и фирменных цветов директором — В работе
- S1-SYNC · Синхронизация модели, проводок, БД, API и прав с утверждёнными решениями — В работе
- A1-04 · Изоляция данных (RLS), конфиденциальность 1005 / 1010 / director — В работе
- R-01 · requests: заявки, три оси статусов, утверждение CEO, резервы, частичные оплаты, возвраты — В работе
- A3-02b · Бюджеты проектов и бюджетный контроль: лимиты при утверждении заявки, порог, превышение — В работе
- A5-01 · Тестовая инфраструктура, property-тесты инвариантов главной книги — В работе
- A5-03 · Security-тесты: обход прав через API, экспорт, файлы; изоляция компаний — В работе
- A5-10 · Учения по восстановлению из резервной копии — В работе

## Последние коммиты интеграционной ветки

```
cee35bd Accept frontend login/2FA package after coordinator run; update roadmap
2ce63b9 Merge branch 'agent/05-ai-audit-qa' into claude/magical-pasteur-brkj49
b5e5fa2 AGENT-05: independent acceptance of counterparties, expenses, projects
e7dbd83 Merge branch 'agent/04-frontend' into claude/magical-pasteur-brkj49
9a1941d docs: API_SPECIFICATION v0.4 — identity, projects, counterparties сверены с кодом; контрольная точка AGENT-04
f70afbf frontend: фактический API identity, пользователи, справочники, проекты и бюджеты; e2e против настоящего backend с 2FA
d34ab41 Accept ledger and treasury (286 backend tests passed); update roadmap and session state
e5fcb00 Merge remote-tracking branch 'origin/agent/02-financial-core' into claude/magical-pasteur-brkj49
0d7c4dc A2-02: казначейство (treasury) — счета, передачи через 1040, резервы, обмен, сверка, API
fa92b85 Integrate frontend account screens, API contract v0.3; fix root gitignore hiding frontend/src/lib
7a9e4a5 Merge branch 'agent/04-frontend' into claude/magical-pasteur-brkj49
c5f0255 Frontend: вернуть в репозиторий src/lib (исключался корневым .gitignore)
```

Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`.
