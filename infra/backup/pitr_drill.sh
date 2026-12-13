#!/usr/bin/env bash
# Учения PostgreSQL PITR (архив WAL + восстановление на момент времени) на ОТДЕЛЬНОМ учебном кластере.
# Только вымышленные данные, только локально или в CI. Основной кластер (порт 5432) не трогается.
#
#   sudo infra/backup/pitr_drill.sh            # одни учения
#   PITR_RUNS=3 PITR_COUNT=200 sudo infra/backup/pitr_drill.sh
#   PITR_BULK_SCALE=30 sudo infra/backup/pitr_drill.sh   # + ~450 МБ балласта pgbench для оценки роста RTO
#
# Сценарий: initdb → archive_mode=on (сегменты WAL шифруются age) → миграции → партия A →
# pg_basebackup (шифруется age) → партия B → точка T и отпечаток БД → партия C → «авария» (DROP DATABASE) →
# восстановление базовой копии + WAL до T → проверки: партии A и B на месте, C нет, отпечаток = отпечатку на T,
# книга сбалансирована, цепочка аудита цела, права роли приложения (check_db_security).
# Итоговые строки: PITR_RESULT run=… rpo_s=… rto_s=… — и PITR_DRILL_OK. Любая ошибка — ненулевой код.
set -euo pipefail

PG_BIN="${PG_BIN:-/usr/lib/postgresql/16/bin}"
BASE="${PITR_BASE:-/var/tmp/fin_pitr}"
PORT="${PITR_PORT:-5433}"
RUNS="${PITR_RUNS:-1}"
COUNT="${PITR_COUNT:-50}"
ARCHIVE_TIMEOUT="${PITR_ARCHIVE_TIMEOUT:-10}"
PY="${PITR_PYTHON:-/home/user/.venvs/fin/bin/python}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PGUSER_OS="${PITR_OS_USER:-postgres}"
OWNER_PW="pitr-drill-only"   # вымышленный пароль учебного кластера, который удаляется в конце
APP_PW="pitr-drill-app"

[ "$PORT" != "5432" ] || { echo "PITR_DRILL_FAILED: порт 5432 — основной кластер, учения запрещены" >&2; exit 2; }

as_pg() { if [ "$(id -u)" = 0 ]; then su "$PGUSER_OS" -s /bin/bash -c "$*"; else bash -c "$*"; fi; }
psql_su() { "$PG_BIN/psql" -X -At -h 127.0.0.1 -p "$PORT" -U postgres -v ON_ERROR_STOP=1 "$@"; }
# Учения выполняются под владельцем схемы (засев, отпечаток и проверки видят все строки);
# права роли приложения fin_app проверяет check_db_security после восстановления.
manage() {
  (cd "$ROOT/backend" && DB_HOST=127.0.0.1 DB_PORT="$PORT" DB_NAME=fin_dev DB_USER=fin_owner \
    DB_PASSWORD="$OWNER_PW" DB_APP_USER=fin_owner DB_APP_PASSWORD="$OWNER_PW" DJANGO_DEBUG=1 DB_APP_ROLE_LOGIN=1 "$PY" manage.py "$@")
}
stop_cluster() { as_pg "'$PG_BIN/pg_ctl' -D '$1' -m fast -w stop" >/dev/null 2>&1 || true; }
start_cluster() { as_pg "'$PG_BIN/pg_ctl' -D '$1' -l '$BASE/pg.log' -w -t 300 -o '-p $PORT -k $BASE' start" >/dev/null; }
now_s() { date +%s.%N; }
elapsed() { awk -v a="$1" -v b="$2" 'BEGIN{printf "%.1f", b-a}'; }

cleanup() {
  stop_cluster "$BASE/data"; stop_cluster "$BASE/restored"
  [ "${PITR_KEEP:-0}" = 1 ] || rm -rf "$BASE" "${PITR_EXTERNAL:-/var/tmp/fin_pitr_external}"
}
trap cleanup EXIT

one_run() {
  local run="$1"
  stop_cluster "$BASE/data"; stop_cluster "$BASE/restored"; rm -rf "$BASE"
  mkdir -p "$BASE"/{wal,base}
  age-keygen -o "$BASE/key.txt" 2>/dev/null
  local recipient; recipient="$(age-keygen -y "$BASE/key.txt")"
  chown -R "$PGUSER_OS" "$BASE" 2>/dev/null || true
  chmod 700 "$BASE"

  as_pg "'$PG_BIN/initdb' -D '$BASE/data' -U postgres --auth=trust -E UTF8 --locale=C.UTF-8" >/dev/null
  cat >>"$BASE/data/postgresql.conf" <<EOF
listen_addresses = '127.0.0.1'
wal_level = replica
archive_mode = on
archive_timeout = ${ARCHIVE_TIMEOUT}
archive_command = 'test ! -f $BASE/wal/%f.age && age -r $recipient -o $BASE/wal/%f.age %p'
EOF
  start_cluster "$BASE/data"
  # Как в docker-compose.prod.yml: fin_owner — начальный пользователь образа postgres (POSTGRES_USER), т. е.
  # суперпользователь кластера; роль приложения fin_app создаёт init.sql без SUPERUSER/BYPASSRLS.
  psql_su -d postgres -c "CREATE ROLE fin_owner LOGIN SUPERUSER PASSWORD '$OWNER_PW'" >/dev/null
  psql_su -d postgres -c "CREATE DATABASE fin_dev OWNER fin_owner" >/dev/null
  PGPASSWORD="$OWNER_PW" "$PG_BIN/psql" -X -q -h 127.0.0.1 -p "$PORT" -U fin_owner -d fin_dev -v ON_ERROR_STOP=1 \
    -f "$ROOT/infra/db/init.sql" >/dev/null
  psql_su -d postgres -c "ALTER ROLE fin_app PASSWORD '$APP_PW'" >/dev/null
  manage migrate --database owner -v0

  # Необязательный балласт объёма (pgbench, отдельная база), чтобы оценить рост RTO с размером кластера.
  if [ "${PITR_BULK_SCALE:-0}" -gt 0 ]; then
    psql_su -d postgres -c "CREATE DATABASE pitr_bulk" >/dev/null
    "$PG_BIN/pgbench" -q -i -s "$PITR_BULK_SCALE" -h 127.0.0.1 -p "$PORT" -U postgres pitr_bulk >/dev/null 2>&1
  fi
  PITR_BATCH=A PITR_COUNT="$COUNT" manage shell -c "exec(open('../infra/backup/pitr_seed.py').read())"
  as_pg "'$PG_BIN/pg_basebackup' -h 127.0.0.1 -p $PORT -U postgres -D '$BASE/base/tmp' -Ft -z -X fetch -c fast"
  age -r "$recipient" -o "$BASE/base/base.tar.gz.age" "$BASE/base/tmp/base.tar.gz"
  rm -rf "$BASE/base/tmp"
  PITR_BATCH=B PITR_COUNT="$COUNT" manage shell -c "exec(open('../infra/backup/pitr_seed.py').read())"
  # Файлы документов (только в режиме полной потери сервера): синтетические файлы в локальном хранилище,
  # записи с sha256 в БД до точки T; каталог архивируется (tar + age) и вместе с ключом уходит во «внешнее» хранилище.
  local docs_n=0
  if [ "${PITR_CLEAN_SERVER:-0}" = 1 ]; then
    docs_n="${PITR_DOCS:-20}"
    mkdir -p "$BASE/documents"
    DOCUMENTS_ROOT="$BASE/documents" PITR_DOCS="$docs_n" manage shell -c "exec(open('../infra/backup/pitr_seed_docs.py').read())"
    tar -C "$BASE/documents" -czf - . | age -r "$recipient" -o "$BASE/base/documents.tar.gz.age"
    (cd "$BASE/documents" && find . -type f -print0 | sort -z | xargs -0 sha256sum) >"$BASE/base/documents.sha256"
  fi

  # Точка T: момент сразу после партии B (время сервера); отпечаток БД на T — эталон для сравнения.
  sleep 1
  local target; target="$(psql_su -d postgres -c "SELECT clock_timestamp()")"
  sleep 1
  manage db_fingerprint >"$BASE/fingerprint_T.txt"
  PITR_BATCH=C PITR_COUNT="$COUNT" manage shell -c "exec(open('../infra/backup/pitr_seed.py').read())"

  # Дождаться архивации сегмента с партией C (по archive_timeout, без принудительного pg_switch_wal), затем авария.
  local t_wait; t_wait="$(now_s)"
  local before; before="$(psql_su -d postgres -c "SELECT archived_count FROM pg_stat_archiver")"
  until [ "$(psql_su -d postgres -c "SELECT archived_count FROM pg_stat_archiver")" -gt "$before" ]; do sleep 0.5; done
  local t_disaster; t_disaster="$(now_s)"
  local last_arch; last_arch="$(psql_su -d postgres -c "SELECT extract(epoch FROM last_archived_time) FROM pg_stat_archiver")"
  # Фактическое окно потерь (RPO): сколько секунд последняя закоммиченная запись (конец партии C) существовала
  # только в WAL сервера, ещё не попав в архив. Если бы сервер погиб в этом окне, запись была бы потеряна.
  # Верхняя граница при малой нагрузке — archive_timeout (+ время копирования сегмента).
  local rpo; rpo="$(elapsed "$t_wait" "$t_disaster")"
  local arch_lag; arch_lag="$(elapsed "$last_arch" "$t_disaster")"
  psql_su -d postgres -c "DROP DATABASE fin_dev WITH (FORCE)" >/dev/null
  stop_cluster "$BASE/data"
  # Режим «полная потеря сервера» (PITR_CLEAN_SERVER=1): каталог данных исходного кластера уничтожается,
  # зашифрованные архивы и ключ переносятся в отдельный каталог, имитирующий внешнее хранилище;
  # восстановление видит только его.
  local src="$BASE"
  if [ "${PITR_CLEAN_SERVER:-0}" = 1 ]; then
    src="${PITR_EXTERNAL:-/var/tmp/fin_pitr_external}"
    rm -rf "$src"; mkdir -p "$src"
    mv "$BASE/wal" "$BASE/base" "$BASE/key.txt" "$src/"
    rm -rf "$BASE/data" "$BASE/documents"
    chown -R "$PGUSER_OS" "$src" 2>/dev/null || true; chmod 700 "$src"
    [ ! -e "$BASE/data" ] && [ ! -e "$BASE/documents" ] || { echo "PITR_DRILL_FAILED: исходный каталог данных не удалён" >&2; exit 1; }
  fi

  # ---- восстановление (RTO отсчитывается отсюда) ----
  local t0; t0="$(now_s)"
  mkdir -p "$BASE/restored"
  age -d -i "$src/key.txt" "$src/base/base.tar.gz.age" | tar -xz -C "$BASE/restored"
  chown -R "$PGUSER_OS" "$BASE/restored" 2>/dev/null || true
  chmod 700 "$BASE/restored"
  cat >>"$BASE/restored/postgresql.conf" <<EOF
archive_mode = off
restore_command = 'age -d -i $src/key.txt -o %p $src/wal/%f.age'
recovery_target_time = '$target'
recovery_target_action = 'promote'
EOF
  touch "$BASE/restored/recovery.signal"
  start_cluster "$BASE/restored"
  until [ "$(psql_su -d postgres -c "SELECT pg_is_in_recovery()")" = f ]; do sleep 0.2; done

  # ---- проверки ----
  local q="SELECT count(*) FROM ledger_journal_entry WHERE description LIKE"
  local a b c
  a="$(psql_su -d fin_dev -c "$q 'PITR-A-%'")"; b="$(psql_su -d fin_dev -c "$q 'PITR-B-%'")"
  c="$(psql_su -d fin_dev -c "$q 'PITR-C-%'")"
  [ "$a" = "$COUNT" ] && [ "$b" = "$COUNT" ] && [ "$c" = 0 ] || {
    echo "PITR_DRILL_FAILED: партии A=$a B=$b C=$c (ожидалось $COUNT/$COUNT/0)" >&2; exit 1; }
  local unbalanced; unbalanced="$(psql_su -d fin_dev -c "SELECT count(*) FROM (SELECT entry_id FROM ledger_entry_line \
    GROUP BY entry_id HAVING sum(CASE WHEN side='DEBIT' THEN amount_base ELSE -amount_base END) <> 0) x")"
  [ "$unbalanced" = 0 ] || { echo "PITR_DRILL_FAILED: несбалансированных проводок $unbalanced" >&2; exit 1; }
  manage db_fingerprint --compare "$BASE/fingerprint_T.txt"
  local docs_root="$BASE/no-documents"
  mkdir -p "$docs_root"
  if [ "$docs_n" -gt 0 ]; then
    docs_root="$BASE/documents-restored"; mkdir -p "$docs_root"
    age -d -i "$src/key.txt" "$src/base/documents.tar.gz.age" | tar -xz -C "$docs_root"
    (cd "$docs_root" && sha256sum --quiet -c "$src/base/documents.sha256") \
      || { echo "PITR_DRILL_FAILED: хеши файлов архива документов не совпали с манифестом" >&2; exit 1; }
  fi
  manage verify_restore --documents-root "$docs_root"
  # Контролируемая порча: подменить один восстановленный файл — сверка с sha256 из БД обязана упасть.
  if [ "$docs_n" -gt 0 ]; then
    local victim; victim="$(find "$docs_root" -type f | sort | head -1)"
    cp "$victim" "$BASE/victim.bak"; printf 'X' | dd of="$victim" bs=1 seek=0 conv=notrunc status=none
    if manage verify_restore --documents-root "$docs_root" >"$BASE/corrupt.log" 2>&1; then
      echo "PITR_DRILL_FAILED: подменённый файл не обнаружен" >&2; exit 1
    fi
    grep -q "sha256 не совпадает" "$BASE/corrupt.log" || { echo "PITR_DRILL_FAILED: нет причины sha256" >&2; exit 1; }
    echo "CORRUPTION_DETECTED_OK file=${victim#$docs_root/}"
    mv "$BASE/victim.bak" "$victim"
    manage verify_restore --documents-root "$docs_root" >/dev/null
  fi
  # Права роли приложения после восстановления: соединение под fin_app (без SUPERUSER/BYPASSRLS, RLS FORCE).
  (cd "$ROOT/backend" && DB_HOST=127.0.0.1 DB_PORT="$PORT" DB_NAME=fin_dev DB_USER=fin_owner DB_PASSWORD="$OWNER_PW" \
    DB_APP_USER=fin_app DB_APP_PASSWORD="$APP_PW" DJANGO_DEBUG=1 DB_APP_ROLE_LOGIN=1 "$PY" manage.py check_db_security)
  local t1; t1="$(now_s)"
  local rto; rto="$(elapsed "$t0" "$t1")"
  local db_size wal_files base_size
  db_size="$(psql_su -d fin_dev -c "SELECT pg_size_pretty(sum(pg_database_size(datname))) FROM pg_database")"
  wal_files="$(find "$src/wal" -name '*.age' | wc -l)"
  base_size="$(du -h "$src/base/base.tar.gz.age" | cut -f1)"
  echo "PITR_RESULT run=$run entries=$((COUNT * 3)) restored_entries=$((a + b)) cluster_size='$db_size' base_backup=$base_size wal_segments=$wal_files archive_timeout_s=$ARCHIVE_TIMEOUT rpo_s=$rpo archive_detect_lag_s=$arch_lag rto_s=$rto clean_server=${PITR_CLEAN_SERVER:-0} documents=$docs_n"
}

for r in $(seq 1 "$RUNS"); do one_run "$r"; done
echo "PITR_DRILL_OK runs=$RUNS"
