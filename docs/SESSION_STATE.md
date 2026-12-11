# Состояние сессии

Собрано автоматически (`tools/session_state.py`): 11.12.2026 22:30 UTC.

- **Этап:** STAGE 1 — разработка T1
- **Координатор сейчас:** Волна 4: backend 499 passed; приняты заявки, подотчёт, поступления; слита независимая проверка ledger/treasury
- **Интеграционная ветка:** `develop` = рабочая ветка сессии `claude/magical-pasteur-brkj49`, HEAD `e492312`
- **Незакоммиченное в интеграционном каталоге:** 4 файлов

## Агенты

| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |
|---|---|---|---|---|---|---|---|
| AGENT-01 | `agent/01-architecture-security` | `88f4743` | 0 | None | — | A1-09 production-контур или остаток A1-07 после решения директора по хранилищу | {'command': 'cd backend && TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q -n 4', 'result': '2 failed, 444 passed — оба падения в apps/treasury/tests/test_api.py (ожидают 403 там, где по канону теперь 404; файл AGENT-02)', 'tests_dir': '../tests: 9 failed, 363 passed, 2 skipped, 1 xfailed — устаревшие ожидания тестов AGENT-05 (перечень в отчёте)', 'ruff': 'All checks passed!', 'makemigrations_check': 'No changes detected', 'pip_audit': '52 пакета, No known vulnerabilities found', 'secret_scan': 'SECRET_SCAN_OK'} |
| AGENT-02 | `agent/02-financial-core` | `1864433` | 1 | — (волна 3 сдана, ждёт приёмки координатора) | — | После приёмки: AGENT-03 переводит возврат аванса на pay_out_from_account и подписывает accountable на register_transfer_listener; AGENT-04 — экраны курсов, переоценки и закрытия года | см. отчёт координатору; запуск: cd backend && TEST_DB_SUFFIX=a02 pytest -q -n 4 |
| AGENT-03 | `agent/03-business-finance` | `d76e729` | 0 | нет (пакет 2 сдан) | ['A3-01 counterparties', 'A3-05a expenses', 'A3-02 projects/contracts/budgets', 'A3-02b budget control', 'R-01 requests (approval, reservation, payments, refunds, occupancy provider)', 'R-02 accountable (issue, confirm, pay from accountable, return to cashier)', 'R-03 document closure (registration, verification -> expense recognition, auto offset, close with accountant limit)', 'A3-03 receivables (customer receipts via 1005/bank, work acceptance with auto offset, customer refund)'] | После приёмки координатором — сторно признания расхода совместно с AGENT-02 | backend полный прогон: 456 passed, 2 failed (устаревшие ожидания сида, исправлены); после исправления затронутые модули + tests/financial/test_budget_control_independent.py --runxfail: 106 passed; ruff: All checks passed; makemigrations --check: No changes detected |
| AGENT-04 | `agent/04-frontend` | `88f4743` | 0 | нет — A4-04/A4-05a выполнено | A4-04/A4-05a: заявки (P-040, P-041, P-043, P-044, P-049), подотчёт (P-055…P-057, P-060), поступления и приёмка (P-077, P-079, только CEO), панели ролей (P-010…P-014) на настоящих API; загрузка файла в documents перед регистрацией документа; чтение признака смены пароля в одном месте (requires_credential_change); закрыт обход маршрута через шаблон с параметром; API_SPECIFICATION v0.6 §31 | ждать директиву координатора | {'build': 'next build 15.5.29 — ✓ Compiled successfully', 'lint': '✔ No ESLint warnings or errors', 'typecheck': 'tsc --noEmit — без ошибок', 'unit': 'vitest: Test Files 8 passed (8), Tests 81 passed (81)', 'e2e': 'playwright против mock-API: 39 passed', 'e2e_real': 'scripts/e2e-real.sh против Django+PostgreSQL (БД fin_e2e_a04): e2e-real: 27 passed, 0 failed', 'npm_audit_prod': 'зависимости не менялись'} |
| AGENT-05 | `agent/05-ai-audit-qa` | `f811508` | 0 | None | Независимая приёмка ledger и treasury (AGENT-02): инварианты книги и касс, конкурентность, конфиденциальность 1005/1010, матрица RBAC для identity и treasury; находки D-09…D-18 | После сдачи requests/accountable: страж матрицы укажет новые маршруты — заполнить, проверить №28 и резерв на заявках; после исправлений владельцев снять соответствующие xfail | 12.12.2026 03:15: 670 passed, 3 skipped, 60 xfailed in 1029.93s (pytest -q ../tests); совместно с backend -n 4: 956 passed, 3 skipped, 60 xfailed; 5 из 72 сценариев пройдено на уровне backend |

## Задачи в работе и на проверке

- D-01 · Финальные документы Design Track; утверждение промпта и фирменных цветов директором — В работе
- S1-SYNC · Синхронизация модели, проводок, БД, API и прав с утверждёнными решениями — В работе
- A1-04 · Изоляция данных (RLS), конфиденциальность 1005 / 1010 / director — В работе
- R-03 · Документы заявки: регистрация, проверка, признание расхода после проверки, закрытие с лимитом бухгалтера — Сдано агентом, ждёт проверки
- A3-02b · Бюджеты проектов и бюджетный контроль: лимиты при утверждении заявки, порог, превышение — В работе
- A4-04 · Заявки: создание, утверждение, оплаты, документы, печать — Сдано агентом, ждёт проверки
- A5-01 · Тестовая инфраструктура, property-тесты инвариантов главной книги — В работе
- A5-03 · Security-тесты: обход прав через API, экспорт, файлы; изоляция компаний — В работе
- A5-10 · Учения по восстановлению из резервной копии — В работе

## Последние коммиты интеграционной ветки

```
e492312 Merge branch 'agent/05-ai-audit-qa' into claude/magical-pasteur-brkj49
f811508 AGENT-05: independent acceptance of ledger and treasury
4a5b8a3 Merge branch 'agent/03-business-finance' into claude/magical-pasteur-brkj49
5ba3b0a Accept FX revaluation, year close, history API (487 backend tests passed)
d76e729 R-03/R-02/A3: серверные документы, D-06/D-07/D-08, синхронизация подотчёта с казначейством, чек-лист закрытия периода, печатная форма, назначение ответственного
0695008 Merge branch 'agent/02-financial-core' into claude/magical-pasteur-brkj49
88f4743 Add gunicorn dependency for production compose
43c0587 Accept money screens; backend 469 passed after foundation fixes; update roadmap
8b8a04a A2-08: лимиты обмена из CompanySettings (строгий вариант), заметки реализации, контрольная точка
8337ca2 A4-04/A4-05a: requires_credential_change, сценарий заявок в e2e-real, API_SPECIFICATION v0.6, контрольная точка
121a3e8 Merge branch 'claude/magical-pasteur-brkj49' into agent/02-financial-core
e91f800 A2-08: переоценка валютных статей, курсы, закрытие года, API истории, проверка резервной копии, слушатели передач, выплата со счёта, Idempotent-Replay
```

Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`.
