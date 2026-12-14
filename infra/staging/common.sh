#!/usr/bin/env bash
# Переменные (REPO_DIR, COMPOSE …) используются подключающими скриптами.
# shellcheck disable=SC2034
# Общие функции скриптов STAGING. Подключается через `source`. Ничего не меняет сам по себе.
set -euo pipefail
STAGING_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INFRA_DIR="$(cd "$STAGING_DIR/.." && pwd)"
REPO_DIR="$(cd "$INFRA_DIR/.." && pwd)"
# Настройки сервера (не секреты): STAGING_HOSTNAME, STAGING_BIND_ADDR, FIN_SECRETS_DIR, FIN_TLS_DIR.
ENV_FILE="${FIN_STAGING_ENV:-/etc/itfin-staging/staging.env}"
# shellcheck source=/dev/null
if [ -f "$ENV_FILE" ]; then set -a; . "$ENV_FILE"; set +a; fi
: "${FIN_SECRETS_DIR:=/etc/itfin-staging/secrets}"
: "${FIN_TLS_DIR:=/etc/itfin-staging/tls}"
: "${FIN_STATE_DIR:=/var/lib/itfin-staging}"   # установленная версия, журнал обновлений, отпечатки
export FIN_SECRETS_DIR FIN_TLS_DIR FIN_STATE_DIR
COMPOSE=(docker compose -p itfin-staging -f "$INFRA_DIR/docker-compose.staging.yml")
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
die() { log "ОШИБКА: $*" >&2; exit 1; }
confirm() {  # опасная операция: требуется ввести слово подтверждения
  local word="$1" msg="$2" ans
  if [ "${FIN_CONFIRM:-}" = "$word" ]; then return 0; fi
  [ -t 0 ] || die "$msg — нужно подтверждение: запустите интерактивно или задайте FIN_CONFIRM=$word"
  read -r -p "$msg. Введите $word для подтверждения: " ans
  [ "$ans" = "$word" ] || die "не подтверждено"
}
bind_addr_private() {  # R93-F3: адрес nginx — только частные диапазоны и loopback; [::], ::0, публичные — отказ
  command -v python3 >/dev/null || die "нет python3 для проверки адреса"
  python3 - "$1" <<'PY'
import ipaddress, sys
raw = sys.argv[1].strip()
if raw.startswith("[") and raw.endswith("]"):
    raw = raw[1:-1]
try:
    ip = ipaddress.ip_address(raw)
except ValueError:
    sys.exit(1)
nets = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
                                          "fc00::/7", "::1/128")]
sys.exit(0 if any(ip.version == n.version and ip in n for n in nets) else 1)
PY
}
require_staging_env() {
  [ -n "${STAGING_HOSTNAME:-}" ] || die "не задан STAGING_HOSTNAME ($ENV_FILE)"
  [ -n "${STAGING_BIND_ADDR:-}" ] || die "не задан STAGING_BIND_ADDR ($ENV_FILE)"
  bind_addr_private "$STAGING_BIND_ADDR" || die "STAGING_BIND_ADDR=$STAGING_BIND_ADDR не является адресом внутренней сети: разрешены только 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 127.0.0.0/8, fc00::/7, ::1 (0.0.0.0 и :: открыли бы порты во все сети)"
  [ -d "$FIN_SECRETS_DIR" ] || die "нет каталога секретов $FIN_SECRETS_DIR (infra/staging/gen-secrets.sh)"
  [ -s "$FIN_TLS_DIR/fullchain.pem" ] && [ -s "$FIN_TLS_DIR/privkey.pem" ] || die "нет сертификата в $FIN_TLS_DIR"
}
