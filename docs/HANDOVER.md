# Передача работы и восстановление после остановки сессии

Проект не начинается заново. Любая новая сессия выполняет шаги по порядку.

## 1. Восстановление
1. `git status` и `git log --oneline -15` в `/home/user/order.ithona.tj` (рабочая ветка сессии; её зеркало — `develop`).
2. `git fetch origin` и проверить ветки `agent/01…05`: `git branch -r`.
3. Прочитать `CLAUDE.md` (канон, решения директора — §10, правила разработки — §11).
4. Прочитать `docs/SESSION_STATE.md`, `docs/AGENT_CHECKPOINTS.json`, `docs/NEXT_ACTIONS.md`, `docs/AUDIT_FINDINGS.md`.
5. Определить незавершённое: задачи со статусом «В работе» и «Сдано агентом, ждёт проверки» в `docs/ROADMAP.json`; ветки агентов с неслитыми коммитами (`git rev-list --count HEAD..origin/agent/0N-…`).
6. Продолжить с места остановки.

## 2. Восстановление среды (контейнер временный)
```
service postgresql start
su postgres -c "psql -c \"CREATE ROLE fin_owner LOGIN SUPERUSER PASSWORD 'devonly'\""   # только среда разработки
/root/.local/bin/uv venv /home/user/.venvs/fin && /root/.local/bin/uv pip install -p /home/user/.venvs/fin -e "backend[dev]"   # уточнить по backend/README
mkdir -p /home/user/wt && for n in 01-architecture-security:a01 02-financial-core:a02 03-business-finance:a03 04-frontend:a04 05-ai-audit-qa:a05; do git worktree add /home/user/wt/${n#*:} origin/agent/${n%:*} -B agent/${n%:*}; done
cd backend && /home/user/.venvs/fin/bin/pytest -q      # убедиться, что интеграционная ветка зелёная
cd frontend && npm ci && npm test
```
Пароль `devonly` — учебный, только для локальной базы разработки; в production не используется.

## 3. Правила работы
- Агент работает в своём worktree и своей ветке, коммитит и отправляет только её.
- После каждой логически завершённой задачи агент обновляет `docs/checkpoints/agent-0N.json` и коммитит.
- Координатор сливает ветку агента в интеграционную только после собственного прогона тестов, затем: `python3 tools/build_roadmap.py set <ID> status=done verified=true tests="…" commit=<хэш>`, `python3 tools/session_state.py`, коммит, `git push origin HEAD && git push origin HEAD:develop`.
- Задача считается выполненной только после проверки координатором; заявление агента основанием не является.
- Без force push, без слияния в `main`, без реальных финансовых данных, без промышленного запуска.

## 4. Если агент был остановлен
1. В его worktree: `git status`, `git log -3`, `git stash list`.
2. Незакоммиченное рабочее состояние не выбрасывать: прогнать тесты; если зелёные — закоммитить как промежуточное, если нет — закоммитить в ветку с пометкой WIP в сообщении.
3. Перезапустить агента с указанием: что уже есть в ветке, что осталось по контрольной точке.

## Заметки 12.12.2026
- После перезапуска контейнера PostgreSQL остановлен: `service postgresql start`. Перед повторным запуском агентов — `ListAgents`, чтобы не создать дубликаты.
- Если агент остановлен лимитом модели: незакоммиченная работа остаётся в его worktree; продолжить сообщением агенту или довести координатором (с прогоном тестов) — так сделано для AGENT-04 и AGENT-05.
- Машина слабая: агентам `pytest -n 2`, у каждого своя тестовая БД; координатор не запускает свои прогоны параллельно с агентскими.
- Итоги приёмки — `docs/STAGE1_ACCEPTANCE_REPORT.md`.

## Заметки 13.12.2026
- Все пять агентов (ветки `agent/0N-…`) слиты; интеграция = `develop`. Последние агентские коммиты: a01 `d3397dc`, a02 `5f82155`, a03 `55a3dbb`, a04 `59efd26`, a05 `e41b56b`.
- Пароль роли разработки `fin_owner` для `createdb`/`dropdb` — через `PGPASSWORD` из `backend/.env.example` (иначе команда ждёт ввода и зависает).
- e2e против настоящего backend запускается только через `bash frontend/scripts/e2e-real.sh` (с `E2E_DB_NAME`), не `node scripts/e2e-real.mjs`.
- Перед Playwright на имитации — `npm run build`: старый `.next` даёт ложные падения.
- Каталог таблиц: `DB_NAME=<чистая база> python manage.py db_schema_doc` → `DATABASE_SCHEMA.md` §9.3; тест `test_schema_doc.py` сторожит полноту.
- Статус CI: `gh api "repos/khudoyorparpishoev0-ops/order.ithona.tj/actions/runs?branch=develop&per_page=3"`.

## Заметки STAGE 2 (13.12.2026)
- Стабильная версия: `dd1de37` (CI 49131572461 success 5/5). Метки на GitHub отклонены (403) — только локальная `baseline-t1-dd1de37`.
- Файлы Claude Designer V1.3 и отчёт CP3 не получены; ждём загрузки директором в репозиторий или в сессию.

## 14.12.2026 — STAGE 2 COMPLETION
Итоговый коммит `078d765`, регрессия и GitHub Actions зелёные. Миграции identity 0008–0013 (сессии и 2FA), importer 0001–0002. Права приложения на таблицы — только через `APP_TABLE_PRIVILEGE_LIMITS` в `backend/apps/core/rls.py` (точечные REVOKE в миграциях перекрываются post_migrate). Подробно — `docs/MORNING_REPORT_2026-12-14.md`.
