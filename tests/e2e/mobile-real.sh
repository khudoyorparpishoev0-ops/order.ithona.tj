#!/usr/bin/env bash
# E2E против НАСТОЯЩЕГО backend (Django + PostgreSQL), без mock-API.
# Поднимает backend на отдельной базе fin_e2e_a05 и собранный frontend и проходит в браузере: вход паролем,
# привязку и проверку 2FA (TOTP считается в тесте из показанного секрета), резервный код, сессии, временный пароль,
# управление пользователями, справочники и проекты по ролям, деньги: счета, передачи директор↔кассир, сверка кассы. Данные вымышленные; база создаётся заново при каждом запуске и принадлежит только этому скрипту.
set -euo pipefail

HERE="$(cd "$(dirname "$0")/../../frontend" && pwd)"; E2E="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$HERE/../backend"
PY="${PYTHON:-/home/user/.venvs/fin/bin/python}"
export DB_NAME="${E2E_DB_NAME:-fin_e2e_a05}"
export DB_USER="${DB_USER:-fin_owner}" DB_HOST="${DB_HOST:-127.0.0.1}" DB_PORT="${DB_PORT:-5432}"
export DB_PASSWORD="${DB_PASSWORD:-devonly}"   # учебный пароль локальной базы разработки
export DJANGO_DEBUG=1 ALLOW_DEBUG_SERVER=1 MFA_REQUIRED=1 MFA_FRESH_SECONDS=15   # локальный тестовый сервер, не развёртывание
export E2E_EMAIL="e2e-ceo@example.test" E2E_PASSWORD="E2e-password-12345"

free_port() { "$PY" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])'; }
wait_http() { for _ in $(seq 1 60); do curl -s -o /dev/null "$1" && return 0; sleep 0.5; done; echo "не дождались $1" >&2; return 1; }

PIDS=()
cleanup() { for p in "${PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done; }
trap cleanup EXIT

echo "== 1. база $DB_NAME"
"$PY" - <<PYEOF
import os, psycopg
name = os.environ["DB_NAME"]
assert name.startswith("fin_e2e_"), "скрипт пересоздаёт только свою базу fin_e2e_*"
with psycopg.connect(dbname="postgres", user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"], host=os.environ["DB_HOST"], port=os.environ["DB_PORT"], autocommit=True) as c:
    c.execute(f'DROP DATABASE IF EXISTS "{name}"')
    c.execute(f'CREATE DATABASE "{name}"')
print("создана")
PYEOF

(cd "$BACKEND" && "$PY" manage.py check >/dev/null)
echo "== 2. миграции"
(cd "$BACKEND" && "$PY" manage.py migrate --no-input | tail -3)

echo "== 3. наполнение (вымышленные данные)"
SEED="$(cd "$BACKEND" && "$PY" manage.py shell < "$E2E/mobile_seed.py" | grep '^SEED ' | cut -c6-)"
export SEED

API_PORT="$(free_port)"; WEB_PORT="$(free_port)"
echo "== 4. backend на :$API_PORT"
(cd "$BACKEND" && exec "$PY" manage.py runserver --noreload "127.0.0.1:$API_PORT") >"$E2E/.mobile-backend.log" 2>&1 &
PIDS+=($!)
wait_http "http://127.0.0.1:$API_PORT/api/v1/auth/csrf"
echo "== 5. frontend на :$WEB_PORT"
cd "$HERE"
[ -f .next/BUILD_ID ] || npm run -s build >/dev/null
API_BASE_URL="http://127.0.0.1:$API_PORT" NEXT_TELEMETRY_DISABLED=1 npx next start -p "$WEB_PORT" >"$E2E/.mobile-frontend.log" 2>&1 &
PIDS+=($!)
wait_http "http://127.0.0.1:$WEB_PORT/login"
echo "== 6. мобильные сценарии"
BASE_URL="http://127.0.0.1:$WEB_PORT" node "$E2E/mobile-real.mjs"
