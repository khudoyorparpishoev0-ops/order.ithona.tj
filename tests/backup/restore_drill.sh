#!/usr/bin/env bash
# Учения по восстановлению на уровне PostgreSQL: pg_dump -> pg_restore в новую БД -> сверка контрольных сумм.
# НЕ проверяет production-контур (шифрование копий, внешнее хранилище, расписание) — это задача AGENT-01.
# Использование: restore_drill.sh <исходная_БД> [<БД_для_восстановления>]
# COMPARE_ONLY=1 — только сверка двух уже существующих БД (используется отрицательным контролем).
# Подключение: стандартные PGHOST/PGPORT/PGUSER/PGPASSWORD. Код возврата 0 — копия восстановлена и совпала.
set -euo pipefail
SRC="${1:?укажите исходную БД}"
DST="${2:-${SRC}_restore_drill}"
KEEP="${KEEP_RESTORED:-0}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"; [ "$KEEP" = 1 ] || dropdb --if-exists "$DST" >/dev/null 2>&1 || true' EXIT

checksums() {  # таблица|число строк|md5 содержимого в детерминированном порядке
  local db="$1"
  psql -X -At -d "$db" -c "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1" | while read -r t; do
    psql -X -At -d "$db" -c "SELECT '$t' || '|' || count(*) || '|' || coalesce(md5(string_agg(md5(r::text), '' ORDER BY md5(r::text))), '-') FROM \"$t\" r"
  done
}
schema_sig() {  # RLS, политики и триггеры тоже должны пережить восстановление
  psql -X -At -d "$1" <<'SQL'
SELECT 'rls|'||relname||'|'||relrowsecurity||'|'||relforcerowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname='public' AND c.relkind='r' ORDER BY 1;
SELECT 'policy|'||tablename||'|'||policyname||'|'||coalesce(qual,'') FROM pg_policies WHERE schemaname='public' ORDER BY 1;
SELECT 'trigger|'||event_object_table||'|'||trigger_name||'|'||event_manipulation FROM information_schema.triggers
 WHERE trigger_schema='public' ORDER BY 1;
SQL
}

echo "[1/5] контрольные суммы исходной БД $SRC"
checksums "$SRC" > "$WORK/src.sum"; schema_sig "$SRC" > "$WORK/src.schema"
if [ "${COMPARE_ONLY:-0}" != 1 ]; then
echo "[2/5] pg_dump"
pg_dump -Fc --no-owner -d "$SRC" -f "$WORK/dump.pgc"
echo "      размер копии: $(stat -c %s "$WORK/dump.pgc") байт, sha256: $(sha256sum "$WORK/dump.pgc" | cut -c1-16)…"
pg_restore --list "$WORK/dump.pgc" > /dev/null
echo "[3/5] pg_restore в $DST"
dropdb --if-exists "$DST"; createdb "$DST"
pg_restore --no-owner --exit-on-error -d "$DST" "$WORK/dump.pgc"
fi
echo "[4/5] контрольные суммы восстановленной БД"
checksums "$DST" > "$WORK/dst.sum"; schema_sig "$DST" > "$WORK/dst.schema"
echo "[5/5] сверка"
diff "$WORK/src.sum" "$WORK/dst.sum" || { echo "ОШИБКА: данные не совпали"; exit 2; }
diff "$WORK/src.schema" "$WORK/dst.schema" || { echo "ОШИБКА: RLS/политики/триггеры не совпали"; exit 3; }
echo "таблиц: $(wc -l < "$WORK/src.sum"), строк всего: $(awk -F'|' '{s+=$2} END {print s}' "$WORK/src.sum"), объектов защиты: $(wc -l < "$WORK/src.schema")"
echo "RESTORE_DRILL_OK"
