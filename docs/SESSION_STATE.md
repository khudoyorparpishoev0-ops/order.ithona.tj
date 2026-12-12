# Состояние сессии

Собрано автоматически (`tools/session_state.py`): 11.12.2026 23:56 UTC.

- **Этап:** STAGE 1 — разработка T1
- **Координатор сейчас:** Backend 548 passed; frontend 89/47/46; ждём AGENT-01, 02, 04, 05
- **Интеграционная ветка:** `develop` = рабочая ветка сессии `claude/magical-pasteur-brkj49`, HEAD `8e14583`
- **Незакоммиченное в интеграционном каталоге:** 4 файлов

## Агенты

| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |
|---|---|---|---|---|---|---|---|
| AGENT-01 | `agent/01-architecture-security` | `9139910` | 0 | нет (пакет 4 сдан) | A1-04: прогон backend в режиме роли приложения; D-14/D-16 общий механизм; ротация ключа 2FA; RBAC 6b; покрытие аудита | по поручению координатора | {'command': 'cd backend && TEST_DB_SUFFIX=a01 /home/user/.venvs/fin/bin/pytest -q -n 4', 'result': '2 failed, 444 passed — оба падения в apps/treasury/tests/test_api.py (ожидают 403 там, где по канону теперь 404; файл AGENT-02)', 'tests_dir': '../tests: 9 failed, 363 passed, 2 skipped, 1 xfailed — устаревшие ожидания тестов AGENT-05 (перечень в отчёте)', 'ruff': 'All checks passed!', 'makemigrations_check': 'No changes detected', 'pip_audit': '52 пакета, No known vulnerabilities found', 'secret_scan': 'SECRET_SCAN_OK'} |
| AGENT-02 | `agent/02-financial-core` | `1982512` | 1 | нет (ждёт следующей директивы) | — | AGENT-03: передать source_type="payment_request" в requests.services.refund | полный прогон backend на 06a537f: 542 passed, 1 skipped in 595.95s (0:09:55); ruff: All checks passed!; makemigrations --check: No changes detected. Тесты каталога tests/ (AGENT-05) с этими изменениями не запускались |
| AGENT-03 | `agent/03-business-finance` | `e6d2c57` | 0 | Пакет 4: подключение сторно операций заявки к /adjustments — полный прогон | Обработчик сторно заявок подключён к adjustments; POST /payment-requests/{id}/corrections; documents.selectors; аудит close_refused | После добавления source_type/source_id в treasury.receive_to_account (AGENT-02) передать их в services.refund и открыть сторно возврата поставщика через /adjustments | см. итоговый отчёт агента (дословный вывод полного прогона на итоговом коммите) |
| AGENT-04 | `agent/04-frontend` | `5b1e757` | 3 | нет (директива выполнена) | экраны корректировок, периодов, финансовых правил, курсов валют; карточки поставщика/заказчика/пользователя/поступления; разрешение превышения бюджета; печатная форма; документы заявки на file_ids; e2e-real расширен | подключить новые команды заявок по docs/REQUESTS_IMPLEMENTATION_NOTES.md п. 11.2 | {'typecheck': 'tsc=0', 'lint': 'eslint=0', 'unit': 'Test Files 8 passed (8); Tests 89 passed (89)', 'build': 'Compiled successfully', 'e2e_mock': '47 passed', 'e2e_real': 'e2e-real: 46 passed, 0 failed (после слияния bca3ff9)'} |
| AGENT-05 | `agent/05-ai-audit-qa` | `5e2bdaf` | 4 | None | Независимая приёмка ledger и treasury (AGENT-02): инварианты книги и касс, конкурентность, конфиденциальность 1005/1010, матрица RBAC для identity и treasury; находки D-09…D-18 | После сдачи requests/accountable: страж матрицы укажет новые маршруты — заполнить, проверить №28 и резерв на заявках; после исправлений владельцев снять соответствующие xfail | 12.12.2026 03:15: 670 passed, 3 skipped, 60 xfailed in 1029.93s (pytest -q ../tests); совместно с backend -n 4: 956 passed, 3 skipped, 60 xfailed; 5 из 72 сценариев пройдено на уровне backend |

## Задачи в работе и на проверке

- D-01 · Финальные документы Design Track; утверждение промпта и фирменных цветов директором — В работе
- S1-SYNC · Синхронизация модели, проводок, БД, API и прав с утверждёнными решениями — В работе
- A1-04 · Изоляция данных (RLS), конфиденциальность 1005 / 1010 / director — В работе
- A5-01 · Тестовая инфраструктура, property-тесты инвариантов главной книги — В работе
- A5-03 · Security-тесты: обход прав через API, экспорт, файлы; изоляция компаний — В работе
- A5-10 · Учения по восстановлению из резервной копии — В работе

## Последние коммиты интеграционной ветки

```
8e14583 Accept request screens (e2e-real 46 passed from integration branch); merge treasury wave 5
19b63ae Merge branch 'agent/02-financial-core' into claude/magical-pasteur-brkj49
f4083a3 Контрольная точка AGENT-02: итоги прогона волны 5
3f63e1d Backend 537 passed (normal and app-role modes); merge request corrections flow
d1f6399 Merge branch 'agent/03-business-finance' into claude/magical-pasteur-brkj49
06a537f Заметки волны 5: D-17, аудит, копия, закрытие 2026, расхождения код↔документы; контрольная точка
a57c4cf История после замены источника — только утверждёнными каналами (сверка, корректировка, закрытие года)
5699f66 Тест: замена источника остатков принимает настоящую копию backup.sh и отклоняет подделку
6066712 Аудит: события хеш-цепочки для резервов, начальных остатков, поступлений, оплат, выплат и кассовой корректировки; резерв после проводки
fc79087 Merge branch 'agent/04-frontend' into claude/magical-pasteur-brkj49
10e066c D-17: счета конфиденциальной стороны передачи вынесены в таблицу «только CEO»
ae8f873 A4: статус страниц T1 в карте страниц, расхождения API, контрольная точка
```

Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`.
