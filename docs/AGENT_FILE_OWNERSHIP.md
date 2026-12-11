# Владение файлами

Один файл — один владелец. Чужие файлы изменяются только через запрос владельцу или ORCHESTRATOR.

| Путь | Владелец |
|---|---|
| `CLAUDE.md`, `README.md` | ORCHESTRATOR |
| `backend/config/**`, `backend/apps/{core,identity,audit}/**`, `infra/**`, `.github/**` | AGENT-01 |
| `backend/apps/documents/**` | AGENT-01 (модели хранения, выдача файлов); AGENT-02 — только `documents/requirements.py`, `documents/allocation.py` |
| `backend/apps/{ledger,treasury,requests,accountable,adjustments}/**` | AGENT-02 |
| `backend/apps/{projects,counterparties,receivables,payables,loans,payroll,recurring,expenses,director,catalog}/**` | AGENT-03 |
| `frontend/**`, `backend/apps/{reports,notifications}/**` | AGENT-04 |
| `backend/apps/{ai,importer}/**`, `tests/**` | AGENT-05 |
| `backend/apps/<module>/tests/**` | владелец модуля (собственные тесты) |
| `backend/pyproject.toml`, lock-файлы, `frontend/package.json` | ORCHESTRATOR по заявке агента |
| `docs/openapi.yaml` (общий API-контракт) | ORCHESTRATOR; изменения предлагают владельцы модулей |

## Документация (`docs/`)
| Файл | Владелец |
|---|---|
| STAGE0_1_REPORT, AGENT_STATUS, ROADMAP (json, md, html; генератор `tools/build_roadmap.py`), CROSS_REVIEW_FINDINGS, STAGE0_REPORT, PROJECT_STATUS, DEVELOPMENT_PLAN, AGENT_TASK_MATRIX, AGENT_FILE_OWNERSHIP, DECISION_LOG, CHANGELOG, RELEASE_CHECKLIST, отчёты `daily/` | ORCHESTRATOR |
| ARCHITECTURE, DATABASE_SCHEMA, RBAC_MATRIX, SECURITY_POLICY, BACKUP_RESTORE_GUIDE, DEPLOYMENT_GUIDE | AGENT-01 |
| FINANCIAL_MODEL, ACCOUNTING_RULES, WORKFLOWS | AGENT-02 |
| BUSINESS_REQUIREMENTS, PROJECT_SCOPE, BUSINESS_PROCESSES, FUTURE_VERSIONS, OPEN_QUESTIONS | AGENT-03 |
| API_SPECIFICATION, UI_CONCEPT, REPORTS_SPEC, UI_PAGE_MAP, MASTER_DESIGN_PROMPT, DESIGN_HANDOFF, USER_GUIDE_* | AGENT-04 |
| AI_ARCHITECTURE, AI_PRIVACY_POLICY, TEST_PLAN, TEST_RESULTS, IMPORT_GUIDE, RISK_REGISTER | AGENT-05 |

## Миграции
- Миграции лежат в своём модуле; агент создаёт миграции только своих модулей.
- FK на чужой модуль добавляется после слияния модуля-цели в `develop`; порядок слияния задаёт ORCHESTRATOR.
- Необратимые миграции и удаление данных — только с разрешения директора.
- Перед слиянием: `makemigrations --check`, применение на пустой БД и на копии `develop`.
