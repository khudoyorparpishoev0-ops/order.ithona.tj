#!/usr/bin/env bash
# Зашифрованная копия (база + документы) в том itfin_staging_backups; --export копирует её в FIN_BACKUP_TARGET.
# Ключ для расшифровки на сервере отсутствует (только публичный ключ age).
source "$(dirname "$0")/common.sh"
out="$("${COMPOSE[@]}" --profile ops run --rm backup | tee /dev/stderr | tail -1)"
case "$out" in BACKUP_OK*) ;; *) die "копия не создана";; esac
dir="$(basename "${out#BACKUP_OK }")"
if [ "${1:-}" = --export ]; then
  : "${FIN_BACKUP_TARGET:?задайте FIN_BACKUP_TARGET}"
  docker run --rm --network none --user 0 -v itfin_staging_backups:/b:ro -v "$FIN_BACKUP_TARGET":/t "$("${COMPOSE[@]}" config --images | grep -m1 backend)" \
    sh -c "cp -a /b/$dir /t/ && cd /t/$dir && sha256sum -c SHA256SUMS"
  log "EXPORT_OK $FIN_BACKUP_TARGET/$dir"
fi
log "BACKUP_OK $dir"
