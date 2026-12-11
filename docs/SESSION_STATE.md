# Состояние сессии

Собрано автоматически (`tools/session_state.py`): 11.12.2026 21:41 UTC.

- **Этап:** STAGE 1 — разработка T1
- **Координатор сейчас:** Волна 3: приняты adjustments/периоды/остатки; заявки и экраны денег на проверке
- **Интеграционная ветка:** `develop` = рабочая ветка сессии `claude/magical-pasteur-brkj49`, HEAD `eb16bc4`
- **Незакоммиченное в интеграционном каталоге:** 4 файлов

## Агенты

| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |
|---|---|---|---|---|---|---|---|
| AGENT-01 | `agent/01-architecture-security` | `94e3956` | 2 | None | — | A1-09 production-контур или остаток A1-07 после решения директора по хранилищу | {'command': 'cd backend && TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q -n 4', 'result': '290 passed (финальный прогон -n 4)', 'ruff': 'All checks passed!', 'makemigrations_check': 'No changes detected'} |
| AGENT-02 | `agent/02-financial-core` | `e6fcdc8` | 0 | — (A2-06 корректировки, A2-07 закрытие периодов, A2-10 источник остатков сданы, ждут приёмки координатора) | — | После приёмки: YEAR_CLOSE и переоценка; AGENT-03 подключает свои проверки закрытия через ledger.hooks.register_close_check | TEST_DB_SUFFIX=a02 pytest -q -n 4 → 309 passed; ruff check . → All checks passed!; makemigrations --check → No changes detected |
| AGENT-03 | `agent/03-business-finance` | `9d2012e` | 0 | None | ['A3-01 counterparties', 'A3-05a expenses', 'A3-02 projects/contracts/budgets', 'A3-02b budget control', 'R-01 requests (approval, reservation, payments, refunds, occupancy provider)', 'R-02 accountable (issue, confirm, pay from accountable, return to cashier)', 'R-03 document closure (registration, verification -> expense recognition, auto offset, close with accountant limit)', 'A3-03 receivables (customer receipts via 1005/bank, work acceptance with auto offset, customer refund)'] | integrate with documents module after AGENT-01 merge; RBAC matrix rows for new routes (AGENT-05) | — |
| AGENT-04 | `agent/04-frontend` | `9d2012e` | 0 | нет — A4-03 «экраны денег на настоящем API treasury» выполнено | A4-03: счета по ролям (P-020…P-025, P-035), передачи с подтверждением, расхождением, отменой и мгновенной передачей директора (P-027, P-028), деньги в пути (P-026), резервы и свободные средства (P-034), начальные остатки (P-036), сверка кассы и история (P-029, P-030), обмен валют (P-031), журнал операций счёта; словари money/recon/moneyCeo по ролям в трёх локалях; API_SPECIFICATION v0.5 §7.6 | Экраны заявок, подотчёта и поступлений — после слияния API AGENT-03; затем отложенные карточки | {'build': 'next build 15.5.29 — ✓ Compiled successfully', 'lint': '✔ No ESLint warnings or errors', 'typecheck': 'tsc --noEmit — без ошибок', 'unit': 'vitest: Test Files 8 passed (8), Tests 81 passed (81)', 'e2e': 'playwright против mock-API: 39 passed', 'e2e_real': 'scripts/e2e-real.sh против Django+PostgreSQL (БД fin_e2e_a04): e2e-real: 27 passed, 0 failed', 'npm_audit_prod': 'зависимости не менялись'} |
| AGENT-05 | `agent/05-ai-audit-qa` | `2ce63b9` | 0 | None | Независимая приёмка модулей AGENT-03 (counterparties, expenses, projects): матрица RBAC для 38 новых пар маршрут×метод, тесты конфиденциальности, бюджетного контроля, параллельности; регистрация маркеров для совместного запуска | После слияния apps.ledger/treasury/requests: пополнить rbac_matrix.py (страж укажет недостающие маршруты), снять пропуск с tests/financial/test_ledger_invariants.py, проверить занятость бюджета по решению №28 на настоящих заявках; после исправления D-06 снять xfail | 12.12.2026 02:11: 371 passed, 3 skipped, 2 xfailed in 211.42s (pytest -q ../tests); совместно с backend: 512 passed, 3 skipped, 2 xfailed; 0 из 72 сценариев закрыто полностью, T-10/T-33/T-36/T-39 частично |

## Задачи в работе и на проверке

- D-01 · Финальные документы Design Track; утверждение промпта и фирменных цветов директором — В работе
- S1-SYNC · Синхронизация модели, проводок, БД, API и прав с утверждёнными решениями — В работе
- A1-04 · Изоляция данных (RLS), конфиденциальность 1005 / 1010 / director — В работе
- R-01 · requests: заявки, три оси статусов, утверждение CEO, резервы, частичные оплаты, возвраты — Сдано агентом, ждёт проверки
- R-02 · accountable: подотчётные средства, сроки, возвраты — Сдано агентом, ждёт проверки
- R-03 · Документы заявки: регистрация, проверка, признание расхода после проверки, закрытие с лимитом бухгалтера — Сдано агентом, ждёт проверки
- A3-02b · Бюджеты проектов и бюджетный контроль: лимиты при утверждении заявки, порог, превышение — В работе
- A3-03 · receivables: поступления, авансы, приёмка работ, дебиторка — Сдано агентом, ждёт проверки
- A4-03 · Кассы, передачи, сверка — Сдано агентом, ждёт проверки
- A5-01 · Тестовая инфраструктура, property-тесты инвариантов главной книги — В работе
- A5-03 · Security-тесты: обход прав через API, экспорт, файлы; изоляция компаний — В работе
- A5-10 · Учения по восстановлению из резервной копии — В работе

## Последние коммиты интеграционной ветки

```
eb16bc4 Merge branch 'agent/02-financial-core' into claude/magical-pasteur-brkj49
e6fcdc8 AGENT-02: заметки по корректировкам, периодам и источнику остатков; контрольная точка
d3c193b A2-06/A2-07/A2-10: корректировки, закрытие периодов, источник начальных остатков; долги API казначейства
9d2012e Merge branch 'agent/04-frontend' into claude/magical-pasteur-brkj49
567ae49 Merge branch 'agent/03-business-finance' into claude/magical-pasteur-brkj49
5886335 Accept documents storage and backup scripts (371 backend tests passed)
05207f3 A4-03: экраны денег на API treasury — счета по ролям, передачи, деньги в пути, резервы, сверка кассы, обмен валют, журнал счёта; контракт API v0.5 §7.6
ed8bcbf Merge branch 'agent/01-architecture-security' into claude/magical-pasteur-brkj49
13b5539 A1-07: резервные копии — backup/verify/restore (pg_dump + документы, шифрование age), тест полного цикла
962080b A3-03: поступления заказчиков, приёмка работ с автозачётом аванса, возврат аванса; контрольная точка
4d2fa49 Accept counterparties, expenses, projects after independent review; roadmap and session state
1d72979 R-01, R-02, R-03: заявки, оплаты (Дт 1210), документы и признание расхода после проверки, закрытие, подотчёт
```

Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`.
