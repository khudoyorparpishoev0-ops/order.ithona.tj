# Состояние сессии

Собрано автоматически (`tools/session_state.py`): 11.12.2026 23:29 UTC.

- **Этап:** STAGE 1 — разработка T1
- **Координатор сейчас:** Волна 5: backend 537/538 в двух режимах; слито сторно по заявкам; агенты 01,02,04,05 в работе
- **Интеграционная ветка:** `develop` = рабочая ветка сессии `claude/magical-pasteur-brkj49`, HEAD `d1f6399`
- **Незакоммиченное в интеграционном каталоге:** 1 файлов

## Агенты

| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |
|---|---|---|---|---|---|---|---|
| AGENT-01 | `agent/01-architecture-security` | `9139910` | 0 | нет (пакет 4 сдан) | A1-04: прогон backend в режиме роли приложения; D-14/D-16 общий механизм; ротация ключа 2FA; RBAC 6b; покрытие аудита | по поручению координатора | {'command': 'cd backend && TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q -n 4', 'result': '2 failed, 444 passed — оба падения в apps/treasury/tests/test_api.py (ожидают 403 там, где по канону теперь 404; файл AGENT-02)', 'tests_dir': '../tests: 9 failed, 363 passed, 2 skipped, 1 xfailed — устаревшие ожидания тестов AGENT-05 (перечень в отчёте)', 'ruff': 'All checks passed!', 'makemigrations_check': 'No changes detected', 'pip_audit': '52 пакета, No known vulnerabilities found', 'secret_scan': 'SECRET_SCAN_OK'} |
| AGENT-02 | `agent/02-financial-core` | `06a537f` | 5 | Волна 5: итоговый прогон | — | Приёмка координатора; AGENT-05 снимает xfail D-17 | полный прогон backend на итоговом коде: 518 passed in 548.08s (0:09:08); ruff: All checks passed!; makemigrations --check: No changes detected |
| AGENT-03 | `agent/03-business-finance` | `e6d2c57` | 0 | Пакет 4: подключение сторно операций заявки к /adjustments — полный прогон | Обработчик сторно заявок подключён к adjustments; POST /payment-requests/{id}/corrections; documents.selectors; аудит close_refused | После добавления source_type/source_id в treasury.receive_to_account (AGENT-02) передать их в services.refund и открыть сторно возврата поставщика через /adjustments | см. итоговый отчёт агента (дословный вывод полного прогона на итоговом коммите) |
| AGENT-04 | `agent/04-frontend` | `832f9cf` | 1 | нет (директива выполнена) | экраны корректировок, периодов, финансовых правил, курсов валют; карточки поставщика/заказчика/пользователя/поступления; разрешение превышения бюджета; печатная форма; документы заявки на file_ids; e2e-real расширен | подключить новые команды заявок по docs/REQUESTS_IMPLEMENTATION_NOTES.md п. 11.2 | {'typecheck': 'tsc=0', 'lint': 'eslint=0', 'unit': 'Test Files 8 passed (8); Tests 89 passed (89)', 'build': 'Compiled successfully', 'e2e_mock': '47 passed', 'e2e_real': 'e2e-real: 46 passed, 0 failed (после слияния bca3ff9)'} |
| AGENT-05 | `agent/05-ai-audit-qa` | `ed75c5f` | 3 | None | Независимая приёмка ledger и treasury (AGENT-02): инварианты книги и касс, конкурентность, конфиденциальность 1005/1010, матрица RBAC для identity и treasury; находки D-09…D-18 | После сдачи requests/accountable: страж матрицы укажет новые маршруты — заполнить, проверить №28 и резерв на заявках; после исправлений владельцев снять соответствующие xfail | 12.12.2026 03:15: 670 passed, 3 skipped, 60 xfailed in 1029.93s (pytest -q ../tests); совместно с backend -n 4: 956 passed, 3 skipped, 60 xfailed; 5 из 72 сценариев пройдено на уровне backend |

## Задачи в работе и на проверке

- D-01 · Финальные документы Design Track; утверждение промпта и фирменных цветов директором — В работе
- S1-SYNC · Синхронизация модели, проводок, БД, API и прав с утверждёнными решениями — В работе
- A1-04 · Изоляция данных (RLS), конфиденциальность 1005 / 1010 / director — В работе
- R-03 · Документы заявки: регистрация, проверка, признание расхода после проверки, закрытие с лимитом бухгалтера — Сдано агентом, ждёт проверки
- A4-04 · Заявки: создание, утверждение, оплаты, документы, печать — Сдано агентом, ждёт проверки
- A5-01 · Тестовая инфраструктура, property-тесты инвариантов главной книги — В работе
- A5-03 · Security-тесты: обход прав через API, экспорт, файлы; изоляция компаний — В работе
- A5-10 · Учения по восстановлению из резервной копии — В работе

## Последние коммиты интеграционной ветки

```
d1f6399 Merge branch 'agent/03-business-finance' into claude/magical-pasteur-brkj49
fc79087 Merge branch 'agent/04-frontend' into claude/magical-pasteur-brkj49
ae8f873 A4: статус страниц T1 в карте страниц, расхождения API, контрольная точка
e6d2c57 Requests: connect operation reversal to adjustments, correction request route, documents selectors, close-refusal audit test
9139910 Merge branch 'agent/02-financial-core' into claude/magical-pasteur-brkj49
cf14bdd Backend 518 passed after foundation pack 4 and requests pack 3
7e3dca2 Merge branch 'claude/magical-pasteur-brkj49' into agent/04-frontend
86e07e3 A4: курсы валют, печатная форма заявки, документы заявки на серверных файлах (file_ids)
44bbd39 Merge remote-tracking branch 'origin/agent/02-financial-core' into agent/03-business-finance
be62f14 A2: тест свойств книги учитывает отдельный ряд номеров конфиденциальных проводок; контрольная точка
bca3ff9 Merge branch 'agent/03-business-finance' into claude/magical-pasteur-brkj49
3378183 Merge branch 'agent/01-architecture-security' into claude/magical-pasteur-brkj49
```

Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`.
