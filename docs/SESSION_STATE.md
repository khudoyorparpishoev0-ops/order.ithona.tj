# Состояние сессии

Собрано автоматически (`tools/session_state.py`): 14.12.2026 23:00 UTC.

- **Этап:** STAGE 3 — подготовка физического сервера, безопасность R-93, предпилотная подготовка
- **Координатор сейчас:** STAGE 3 завершён на fa57c14: регрессия зелёная (backend 992/993/994, tests 2100+8xfail x2, vitest 114, Playwright 87, e2e-real 62), CI 49404045055 6/6. Отчёт docs/IT-HONA_FINANCE_2027_STAGE3_NIGHT_REPORT_2026-12-15.md, 3 архива в deliverables/. Далее — решения директора №9, R-93, №17, №100; файлы Designer.
- **Интеграционная ветка:** `develop` = рабочая ветка сессии `claude/magical-pasteur-brkj49`, HEAD `5f7a9ca`
- **Незакоммиченное в интеграционном каталоге:** 4 файлов

## Агенты

| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |
|---|---|---|---|---|---|---|---|
| AGENT-01 | `agent/01-architecture-security` | `eecc94c` | 0 | D-23 + R93-F1/F2/F3 — готово, ожидает CI и приёмки AGENT-05 | R93-F2: исправлен тест (transaction=True ломал flush/content types последующих транзакционных тестов в CI) | Дождаться CI; AGENT-05 принимает D-23 и R93-F1..F3 | {'local_core_identity_normal': '237 passed, 2 skipped', 'local_core_identity_strict_TEST_AS_APP_ROLE_2': '238 passed, 1 skipped', 'ruff': 'All checks passed!', 'makemigrations_check': 'No changes detected', 'shellcheck_warning': '0 замечаний (infra/staging, infra/ci, infra/backup, infra/db, infra/security)', 'ci_staging_49378813310_ae2ea33': 'success (STAGING_SMOKE_OK)', 'ci_backend_containers_f531b26_5cdb120': 'success'} |
| AGENT-02 | `agent/02-financial-core` | `c2fa5cc` | 0 | нет (STAGE 3 пакет AGENT-02 завершён) | A2-09 закрытие периодов T2; D-23 adjustments; D-54 treasury; e2e денежного потока; независимая проверка DIR_SETTLE_OUT (393c721) — принято с D-53 | ждать приёмки AGENT-05 и указаний координатора | tests/ обычный: 1981 passed, 3 skipped, 12 xfailed; tests/ строгий (TEST_AS_APP_ROLE=2): 1981 passed, 3 skipped, 12 xfailed (до исправления: 23 failed). Мутации SUP_OFFSET: двойная проводка — старый хелпер ловит 2 теста, новый 3; потерянная проводка — старый 3, новый 4. ruff: All checks passed |
| AGENT-03 | `agent/03-business-finance` | `5e7b5ae` | 0 | STAGE 3 §21/§31/§34/§40/§42 — выполнено | D-53 (повтор ключа после изменения сальдо), валютный тест DIR_SETTLE_OUT, WORKFLOWS §9.1: over_limit блокирует закрытие, проверки ведомостей и процентов по займам (предупреждения) | Независимая приёмка D-53 и §9.1; AGENT-02 — посмотреть селектор ledger.selectors.entry_by_idempotency_key | projects: 57 passed (обычный a03), 57 passed (строгий a03s); тесты D-07 падают при снятом @idempotent |
| AGENT-04 | `agent/04-frontend` | `c44780d` | 0 | STAGE 3 §32/§36–§39/§41/§49 — завершено | Сравнение карт v0.2/v1.2, слой Concept A за флагом, требования frontend к STAGING, адаптивность 8 ширин, архив Designer Sync V1.3 | Ждать архив Claude Designer; затем python3 -I tools/diff_ui_maps.py --designer <архив> | {'lint': 'No ESLint warnings or errors', 'vitest': '114 passed (114)', 'playwright_mock': '87 passed (3.0m)', 'widths': '8 passed; мутация (широкий блок) — падает', 'ui_map': 'UI_MAP_IDS_OK, UI_PAGE_MAP_COUNTS_OK'} |
| AGENT-05 | `agent/05-ai-audit-qa` | `fa57c14` | 0 | ожидание следующих коммитов на приёмку | R-93 вариант 4 и комплект STAGING (ae2ea33) приняты с замечаниями R93-F1..F3; c2fa5cc, 5e7b5ae, seed_demo приняты | повторная приёмка R93-F1..F3 после исправлений AGENT-01; D-23 documents (2 xfail) | {'upgrade_regression': 'UPGRADE_REGRESSION_OK base=dd1de37 (старое: 9 FAIL ожидаемо; после обновления и чистая: 13/13 OK)', 'importer_a05': '26 passed', 'importer_a05s': '26 passed', 'load_local_5': '511 req, 0 fail, p95 160 ms', 'load_local_10': '959 req, 0 fail, p95 210 ms'} |

## Задачи в работе и на проверке

- D-01 · Финальные документы Design Track; утверждение промпта и фирменных цветов директором — В работе
- S1-SYNC · Синхронизация модели, проводок, БД, API и прав с утверждёнными решениями — В работе
- A1-07b · WAL-архив и восстановление на момент времени (pgBackRest/WAL-G), замер RTO на объёме, близком к промышленному — В работе
- A1-09 · Production-контур: Nginx, HTTPS, secret scanning, аудит зависимостей — В работе
- A3-09 · director: личные взаиморасчёты директора — В работе
- A4-08 · 16 отчётов, PDF и Excel, платёжный календарь — В работе
- A5-04 · importer: мастер импорта, шаблоны, дубликаты — В работе

## Последние коммиты интеграционной ветки

```
5f7a9ca Roadmap: PHYSICAL SERVER READINESS section, STAGE 3 task updates, decision log D-036..D-038
fa57c14 AGENT-05: re-acceptance of R93-F1..F3 and D-23 documents (eecc94c) with mutations; XFAIL register now 8 (all await director)
2651af9 Merge branch 'agent/01-architecture-security' into claude/magical-pasteur-brkj49
eecc94c R93-F2: тест подделки django_migrations без transaction=True (устраняет 6 errors в CI backend)
4c2b813 R-93 review (AGENT-05): F1 libpq vars block web/worker start, F2 Django service tables read-only for fin_app, F3 STAGING_BIND_ADDR private ranges only
66fa8b6 D-23 (documents/files): role that cannot see the owner object gets 404 instead of an empty list; matrix xfail removed
9102d1b AGENT-05: checkpoint
3fad13c AGENT-05: independent acceptance of R-93 option 4 and STAGING kit (ae2ea33) on an isolated cluster; R93-F1..F3; RISK_REGISTER R-93 partially mitigated; 72h programme aligned with scripts; probe ledger check under app role with context
779e94e Merge branch 'agent/01-architecture-security' into claude/magical-pasteur-brkj49
5ff3cb1 AGENT-01 checkpoint STAGE 3; SECURITY_POLICY R-93 process credentials
ae2ea33 STAGING: restore key copy readable by container uid, export copy as root without network
65cf8ce backend image: postgresql-client-16 from PGDG (pg_dump 15 from bookworm refused to dump server 16; found by CI staging backup step)
```

Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`.
