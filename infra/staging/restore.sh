#!/usr/bin/env bash
# Восстановление копии <каталог> в НОВУЮ базу fin_staging_r<UTC> со сверкой документов.
# С --swap (опасно, требует подтверждения): остановка приложений, текущая база переименовывается в
# fin_staging_pre_<UTC> (НЕ удаляется), восстановленная становится fin_staging, затем миграции и healthcheck.
# Нужен закрытый ключ age: FIN_RESTORE_IDENTITY=/путь/к/ключу (принести на время восстановления и удалить после).
source "$(dirname "$0")/common.sh"
DIR="${1:?каталог копии, например fin-backup-20261215T010000Z}"; SWAP="${2:-}"
: "${FIN_RESTORE_IDENTITY:?задайте FIN_RESTORE_IDENTITY (закрытый ключ age)}"
[ -r "$FIN_RESTORE_IDENTITY" ] || die "ключ $FIN_RESTORE_IDENTITY не читается"
# Контейнер восстановления работает от uid 10001: временная копия ключа, читаемая только им (под root) или
# пользователем запуска (без root, например CI); каталог 0700, копия удаляется при любом завершении.
KEYDIR="$(mktemp -d)"; chmod 700 "$KEYDIR"
trap 'shred -u "$KEYDIR/age.key" 2>/dev/null || rm -f "$KEYDIR/age.key"; rmdir "$KEYDIR" 2>/dev/null || true' EXIT
if [ "$(id -u)" = 0 ]; then install -m 400 -o 10001 "$FIN_RESTORE_IDENTITY" "$KEYDIR/age.key"
else install -m 444 "$FIN_RESTORE_IDENTITY" "$KEYDIR/age.key"; fi
export FIN_RESTORE_IDENTITY="$KEYDIR/age.key"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"; NEW="fin_staging_r${STAMP,,}"; NEW="${NEW//[^a-z0-9_]/}"
out="$("${COMPOSE[@]}" --profile restore run --rm -T -e TARGET_DB="$NEW" -e DOCUMENTS_RESTORE_ROOT="/app/var/restore/$NEW" restore "/app/var/backups/$DIR")" \
  || { echo "$out"; die "восстановление не прошло"; }
echo "$out"
[ "$(tail -1 <<<"$out" | cut -d' ' -f1)" = RESTORE_OK ] || die "восстановление не подтверждено"
log "RESTORE_OK в базу $NEW (рабочая база не тронута)"
[ "$SWAP" = --swap ] || { log "Для замены рабочей базы: $0 $DIR --swap"; exit 0; }
confirm SWAP "Рабочая база fin_staging будет заменена копией $DIR (старая сохранится как fin_staging_pre_${STAMP,,})"
"${COMPOSE[@]}" stop backend worker beat frontend nginx
psqla() { "${COMPOSE[@]}" exec -T postgres psql -X -v ON_ERROR_STOP=1 -U fin_dbadmin -d postgres "$@"; }
psqla -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='fin_staging' AND pid<>pg_backend_pid();" >/dev/null
psqla -c "ALTER DATABASE fin_staging RENAME TO fin_staging_pre_${STAMP,,};"
psqla -c "ALTER DATABASE $NEW RENAME TO fin_staging;"
psqla -c "ALTER DATABASE fin_staging SET fin.env = 'staging'; REVOKE ALL ON DATABASE fin_staging FROM PUBLIC; GRANT CONNECT ON DATABASE fin_staging TO fin_app, fin_migrate, fin_worker, fin_maint, fin_backup;"
docker run --rm --network none -v itfin_staging_restoredocs:/r:ro -v itfin_staging_documents:/d "$("${COMPOSE[@]}" config --images | grep -m1 backend)" \
  sh -c "mkdir -p /d/.pre_$STAMP && find /d -mindepth 1 -maxdepth 1 ! -name '.pre_*' -exec mv {} /d/.pre_$STAMP/ \; && cp -a /r/$NEW/. /d/"
"${COMPOSE[@]}" run --rm migrate
"${COMPOSE[@]}" up -d
bash "$STAGING_DIR/healthcheck.sh"
log "SWAP_OK: рабочая база = копия $DIR; прежняя — fin_staging_pre_${STAMP,,}"
