#!/usr/bin/env bash
# Генерирует уникальные секреты STAGING в $FIN_SECRETS_DIR (по умолчанию /etc/itfin-staging/secrets).
# Существующие файлы не перезаписываются (повторный запуск безопасен); --rotate NAME заменяет один секрет.
# Значения не печатаются. Каталог 0700 (root), файлы 0644 — их читают процессы контейнеров (uid 10001),
# а снаружи каталога они недоступны. Публичный ключ age для копий кладёт администратор (backup_age_recipients);
# закрытый ключ age хранится ВНЕ сервера.
source "$(dirname "$0")/common.sh"
umask 077
mkdir -p "$FIN_SECRETS_DIR"; chmod 700 "$FIN_SECRETS_DIR"
rnd() { openssl rand -hex 32; }
write() {  # имя, значение
  local f="$FIN_SECRETS_DIR/$1"
  if [ -e "$f" ] && [ "${ROTATE:-}" != "$1" ]; then log "есть: $1"; return; fi
  if [ -e "$f" ]; then cp -p "$f" "$f.prev"; log "прежнее значение $1 сохранено в $1.prev (удалить после применения)"; fi
  printf '%s' "$2" > "$f.tmp"; chmod 644 "$f.tmp"; mv "$f.tmp" "$f"; log "создан: $1"
}
ROTATE=""
if [ "${1:-}" = "--rotate" ]; then
  ROTATE="${2:?имя секрета}"
  confirm ROTATE "Замена секрета $ROTATE: после неё нужно применить его в БД/сервисах (см. инструкцию, раздел «Ротация»)"
fi
command -v openssl >/dev/null || die "нет openssl"
for n in db_admin_password db_app_password db_migrate_password db_worker_password db_maint_password \
         db_backup_password django_secret_key; do write "$n" "$(rnd)"; done
REDIS_PW="$(cat "$FIN_SECRETS_DIR/redis_password" 2>/dev/null || true)"
if [ -z "$REDIS_PW" ] || [ "$ROTATE" = redis_password ]; then REDIS_PW="$(rnd)"; ROTATE_SAVE="$ROTATE"; ROTATE=redis_password
  write redis_password "$REDIS_PW"; ROTATE=redis_url; write redis_url "redis://:$REDIS_PW@redis:6379/0"; ROTATE="$ROTATE_SAVE"
else write redis_url "redis://:$REDIS_PW@redis:6379/0"; fi
write mfa_encryption_key "$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode(),end="")')"
if [ ! -s "$FIN_SECRETS_DIR/backup_age_recipients" ]; then
  log "ВНИМАНИЕ: положите публичный ключ age (age1…) в $FIN_SECRETS_DIR/backup_age_recipients — без него копии не создаются"
fi
log "SECRETS_OK $FIN_SECRETS_DIR"
