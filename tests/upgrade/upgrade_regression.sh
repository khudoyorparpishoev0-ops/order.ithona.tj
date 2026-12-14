#!/usr/bin/env bash
# Регрессия D-42…D-52 при чистой установке и при обновлении существующей базы (STAGE 3 §10).
# Только изолированные тестовые базы на локальном PostgreSQL разработки; production и сервер компании не трогает.
#
#   tests/upgrade/upgrade_regression.sh            # базовая версия по умолчанию dd1de37 (identity до 0008)
#   UPGRADE_BASE=<sha> tests/upgrade/upgrade_regression.sh
#
# Шаги:
#  1. база «old»: миграции и засев кодом базовой версии (отдельный git worktree), зонды обязаны ПРОВАЛИТЬСЯ —
#     это доказывает, что зонды действительно ловят отсутствие защиты;
#  2. та же база обновляется текущим кодом (migrate) — зонды обязаны пройти, данные засева сохранены;
#  3. чистая база: миграции и засев текущим кодом — зонды обязаны пройти.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="${PY:-/home/user/.venvs/fin/bin/python}"
BASE="${UPGRADE_BASE:-dd1de37}"
WORK="${UPGRADE_WORK:-$(mktemp -d)}"
SUFFIX="${TEST_DB_SUFFIX:-upg}"
DB_UP="fin_upg_${SUFFIX}"
DB_CLEAN="fin_upg_clean_${SUFFIX}"
export PGPASSWORD="${PGPASSWORD:-devonly}" PGHOST="${PGHOST:-127.0.0.1}" PGUSER="${PGUSER:-fin_owner}"
case "$DB_UP$DB_CLEAN" in *prod*) echo "отказ: имя базы похоже на production" >&2; exit 2;; esac

fail() { echo "UPGRADE_REGRESSION_FAILED: $*" >&2; exit 1; }
run() { (cd "$1/backend" && DB_NAME="$2" "$PY" manage.py "${@:3}"); }
shellx() { run "$1" "$2" shell -c "exec(open('$3').read())"; }

git -C "$ROOT" worktree add -f --detach "$WORK/old" "$BASE" >/dev/null
trap 'git -C "$ROOT" worktree remove --force "$WORK/old" >/dev/null 2>&1 || true; dropdb --if-exists "$DB_UP"; dropdb --if-exists "$DB_CLEAN"' EXIT

for db in "$DB_UP" "$DB_CLEAN"; do dropdb --if-exists "$db"; createdb "$db"; done

echo "== 1. база на версии $BASE"
run "$WORK/old" "$DB_UP" migrate -v0
shellx "$WORK/old" "$DB_UP" "$ROOT/tests/upgrade/seed.py" | grep UPGRADE_SEED_OK
if shellx "$ROOT" "$DB_UP" "$ROOT/tests/upgrade/probe.py" > "$WORK/old.txt" 2>&1; then
  cat "$WORK/old.txt"; fail "зонды прошли на базе без защиты — они ничего не проверяют"
fi
grep -E "^PROBE|UPGRADE_PROBES" "$WORK/old.txt"
echo "OLD_STATE_PROBES_FAIL_AS_EXPECTED"

echo "== 2. обновление до текущей версии"
run "$ROOT" "$DB_UP" migrate -v0
shellx "$ROOT" "$DB_UP" "$ROOT/tests/upgrade/probe.py" | grep -E "^PROBE|UPGRADE_PROBES" | tee "$WORK/up.txt"
grep -q UPGRADE_PROBES_OK "$WORK/up.txt" || fail "после обновления"

echo "== 3. чистая установка текущей версии"
run "$ROOT" "$DB_CLEAN" migrate -v0
shellx "$ROOT" "$DB_CLEAN" "$ROOT/tests/upgrade/seed.py" | grep UPGRADE_SEED_OK
shellx "$ROOT" "$DB_CLEAN" "$ROOT/tests/upgrade/probe.py" | grep -E "^PROBE|UPGRADE_PROBES" | tee "$WORK/clean.txt"
grep -q UPGRADE_PROBES_OK "$WORK/clean.txt" || fail "чистая установка"
echo "UPGRADE_REGRESSION_OK base=$BASE"
