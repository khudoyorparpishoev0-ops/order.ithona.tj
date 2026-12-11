# Состояние сессии

Собрано автоматически (`tools/session_state.py`): 11.12.2026 22:13 UTC.

- **Этап:** STAGE 1 — разработка T1
- **Координатор сейчас:** Волна 3: backend 469 passed; frontend 88/43/35; заявки на доработке у AGENT-03
- **Интеграционная ветка:** `develop` = рабочая ветка сессии `claude/magical-pasteur-brkj49`, HEAD `8337ca2`
- **Незакоммиченное в интеграционном каталоге:** 4 файлов

## Агенты

| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |
|---|---|---|---|---|---|---|---|
| AGENT-01 | `agent/01-architecture-security` | `eb5ca96` | 0 | None | — | A1-09 production-контур или остаток A1-07 после решения директора по хранилищу | {'command': 'cd backend && TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q -n 4', 'result': '2 failed, 444 passed — оба падения в apps/treasury/tests/test_api.py (ожидают 403 там, где по канону теперь 404; файл AGENT-02)', 'tests_dir': '../tests: 9 failed, 363 passed, 2 skipped, 1 xfailed — устаревшие ожидания тестов AGENT-05 (перечень в отчёте)', 'ruff': 'All checks passed!', 'makemigrations_check': 'No changes detected', 'pip_audit': '52 пакета, No known vulnerabilities found', 'secret_scan': 'SECRET_SCAN_OK'} |
| AGENT-02 | `agent/02-financial-core` | `8b8a04a` | 3 | — (волна 3 сдана, ждёт приёмки координатора) | — | После приёмки: AGENT-03 переводит возврат аванса на pay_out_from_account и подписывает accountable на register_transfer_listener; AGENT-04 — экраны курсов, переоценки и закрытия года | см. отчёт координатору; запуск: cd backend && TEST_DB_SUFFIX=a02 pytest -q -n 4 |
| AGENT-03 | `agent/03-business-finance` | `74dd665` | 2 | None | ['A3-01 counterparties', 'A3-05a expenses', 'A3-02 projects/contracts/budgets', 'A3-02b budget control', 'R-01 requests (approval, reservation, payments, refunds, occupancy provider)', 'R-02 accountable (issue, confirm, pay from accountable, return to cashier)', 'R-03 document closure (registration, verification -> expense recognition, auto offset, close with accountant limit)', 'A3-03 receivables (customer receipts via 1005/bank, work acceptance with auto offset, customer refund)'] | integrate with documents module after AGENT-01 merge; RBAC matrix rows for new routes (AGENT-05) | — |
| AGENT-04 | `agent/04-frontend` | `8337ca2` | 0 | нет — A4-04/A4-05a выполнено | A4-04/A4-05a: заявки (P-040, P-041, P-043, P-044, P-049), подотчёт (P-055…P-057, P-060), поступления и приёмка (P-077, P-079, только CEO), панели ролей (P-010…P-014) на настоящих API; загрузка файла в documents перед регистрацией документа; чтение признака смены пароля в одном месте (requires_credential_change); закрыт обход маршрута через шаблон с параметром; API_SPECIFICATION v0.6 §31 | ждать директиву координатора | {'build': 'next build 15.5.29 — ✓ Compiled successfully', 'lint': '✔ No ESLint warnings or errors', 'typecheck': 'tsc --noEmit — без ошибок', 'unit': 'vitest: Test Files 8 passed (8), Tests 81 passed (81)', 'e2e': 'playwright против mock-API: 39 passed', 'e2e_real': 'scripts/e2e-real.sh против Django+PostgreSQL (БД fin_e2e_a04): e2e-real: 27 passed, 0 failed', 'npm_audit_prod': 'зависимости не менялись'} |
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
- A4-04 · Заявки: создание, утверждение, оплаты, документы, печать — Сдано агентом, ждёт проверки
- A5-01 · Тестовая инфраструктура, property-тесты инвариантов главной книги — В работе
- A5-03 · Security-тесты: обход прав через API, экспорт, файлы; изоляция компаний — В работе
- A5-10 · Учения по восстановлению из резервной копии — В работе

## Последние коммиты интеграционной ветки

```
8337ca2 A4-04/A4-05a: requires_credential_change, сценарий заявок в e2e-real, API_SPECIFICATION v0.6, контрольная точка
f9387e4 Merge branch 'claude/magical-pasteur-brkj49' into agent/04-frontend
3d78bde A4-04: e2e-real — сценарий заявки на настоящем backend; получатель оплаты; обвязка стенда
58f2ebe Merge branch 'agent/01-architecture-security' into claude/magical-pasteur-brkj49
eb5ca96 identity: RLS на дочерних таблицах; documents: очистка осиротевших файлов; core: рендерер без float; A1-09: nginx, production compose, secret scan, аудит зависимостей в CI; документация интерфейсов
ffaa31b A4-04: экраны заявок, подотчёта, поступлений, панели ролей; закрыт обход маршрута через шаблон с параметром
550f21c Accept adjustments, period closing, opening source; requests and money screens in review
94e3956 core/documents: селекторы документов и курса, настройки компании (лимиты обмена, API только CEO, аудит)
eb16bc4 Merge branch 'agent/02-financial-core' into claude/magical-pasteur-brkj49
bef59cd identity/core: закрытый для роли ресурс отвечает 404 с записью в аудит; /auth/me без слова password; уникальное имя ограничения documents
e6fcdc8 AGENT-02: заметки по корректировкам, периодам и источнику остатков; контрольная точка
d3c193b A2-06/A2-07/A2-10: корректировки, закрытие периодов, источник начальных остатков; долги API казначейства
```

Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`.
