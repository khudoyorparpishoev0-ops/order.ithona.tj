#!/usr/bin/env bash
# SERVER_PREFLIGHT_CHECK: проверка сервера перед установкой STAGING. ТОЛЬКО ЧТЕНИЕ — ничего не меняет.
# Итог: PREFLIGHT_OK (все обязательные проверки прошли) или PREFLIGHT_FAILED; предупреждения — WARN.
# Пороги: минимум 4 vCPU / 8 ГБ RAM / 160 ГБ диска; рекомендуется 8 vCPU / 16 ГБ / 500 ГБ (docs/SERVER_REQUIREMENTS.md).
set -uo pipefail
FAIL=0
ok()   { echo "OK   $*"; }
warn() { echo "WARN $*"; }
bad()  { echo "FAIL $*"; FAIL=1; }
DATA_DIR="${FIN_DATA_DIR:-/var/lib/docker}"
BACKUP_TARGET="${FIN_BACKUP_TARGET:-}"

cpu=$(nproc 2>/dev/null || echo 0)
if [ "$cpu" -ge 8 ]; then ok "CPU: $cpu vCPU"; elif [ "$cpu" -ge 4 ]; then warn "CPU: $cpu vCPU (минимум, рекомендуется 8)"; else bad "CPU: $cpu vCPU < 4"; fi
mem_kb=$(awk '/MemTotal/{print $2}' /proc/meminfo); mem_gb=$((mem_kb / 1024 / 1024))
if [ "$mem_kb" -ge 15000000 ]; then ok "RAM: ${mem_gb} ГБ"; elif [ "$mem_kb" -ge 7500000 ]; then warn "RAM: ${mem_gb} ГБ (минимум, рекомендуется 16)"; else bad "RAM: ${mem_gb} ГБ < 8"; fi
probe_dir="$DATA_DIR"; [ -d "$probe_dir" ] || probe_dir=/
free_gb=$(df -BG --output=avail "$probe_dir" | tail -1 | tr -dc 0-9)
if [ "$free_gb" -ge 450 ]; then ok "диск ($probe_dir): свободно ${free_gb} ГБ"; elif [ "$free_gb" -ge 150 ]; then warn "диск: свободно ${free_gb} ГБ (минимум, рекомендуется 500)"; else bad "диск: свободно ${free_gb} ГБ < 160"; fi
dev=$(df --output=source "$probe_dir" | tail -1); base=$(basename "$(readlink -f "$dev")" | sed 's/[0-9]*$//;s/p$//')
rot=$(cat "/sys/block/$base/queue/rotational" 2>/dev/null || echo "?")
case "$rot" in 0) ok "тип диска: SSD/NVMe ($base)";; 1) warn "тип диска: HDD ($base) — для БД нужен SSD";; *) warn "тип диска не определён ($dev; в ВМ это нормально — уточните у администратора гипервизора)";; esac
. /etc/os-release 2>/dev/null || true
if [ "${ID:-}" = ubuntu ] && [ "${VERSION_ID:-}" = "24.04" ]; then ok "ОС: $PRETTY_NAME"; else warn "ОС: ${PRETTY_NAME:-неизвестно} (проверено на Ubuntu 24.04 LTS)"; fi
ip -brief link 2>/dev/null | awk '$1!="lo"{print "OK   сеть: "$1" "$2}' || warn "нет утилиты ip"
for path in /sys/class/net/*; do i="${path##*/}"; [ "$i" = lo ] && continue; [ -e "$path" ] || continue
  sp=$(cat "/sys/class/net/$i/speed" 2>/dev/null || echo "?"); [ "$sp" = "?" ] || { [ "$sp" -ge 1000 ] && ok "скорость $i: ${sp} Мбит/с" || warn "скорость $i: ${sp} Мбит/с < 1000"; }
done
if getent hosts github.com >/dev/null; then ok "DNS: разрешает имена"; else bad "DNS: имена не разрешаются"; fi
if command -v timedatectl >/dev/null; then
  s=$(timedatectl show -p NTPSynchronized --value 2>/dev/null || echo no)
  [ "$s" = yes ] && ok "время синхронизировано (NTP)" || bad "время НЕ синхронизировано: сессии и 2FA зависят от точного времени"
else warn "timedatectl нет — проверьте NTP вручную"; fi
tz=$(cat /etc/timezone 2>/dev/null || timedatectl show -p Timezone --value 2>/dev/null || echo "?"); ok "часовой пояс системы: $tz (данные хранятся в UTC, отображение Asia/Dushanbe)"
if command -v docker >/dev/null; then
  ok "docker: $(docker --version)"
  docker compose version >/dev/null 2>&1 && ok "docker compose: $(docker compose version --short)" || bad "нет docker compose v2"
  docker info >/dev/null 2>&1 && ok "docker daemon доступен" || warn "docker daemon недоступен текущему пользователю"
else warn "docker не установлен (ставится по инструкции, раздел 6)"; fi
for p in 80 443; do
  if ss -ltnH "( sport = :$p )" 2>/dev/null | grep -q .; then warn "порт $p уже занят"; else ok "порт $p свободен"; fi
done
for p in 5432 6379; do
  if ss -ltnH "( sport = :$p )" 2>/dev/null | grep -q .; then warn "порт $p слушается на хосте — БД/Redis не должны быть доступны из сети"; fi
done
if [ -n "$BACKUP_TARGET" ]; then
  if [ -d "$BACKUP_TARGET" ] && [ -w "$BACKUP_TARGET" ]; then
    bfree=$(df -BG --output=avail "$BACKUP_TARGET" | tail -1 | tr -dc 0-9)
    [ "$(df --output=source "$BACKUP_TARGET" | tail -1)" = "$dev" ] && warn "каталог копий на том же диске, что и данные — нужно отдельное хранилище" || ok "копии: отдельное устройство"
    [ "$bfree" -ge 250 ] && ok "место под копии: ${bfree} ГБ" || warn "место под копии: ${bfree} ГБ (< 250)"
  else bad "каталог копий $BACKUP_TARGET недоступен для записи"; fi
else warn "FIN_BACKUP_TARGET не задан: отдельное хранилище копий не проверено"; fi
command -v openssl >/dev/null && ok "openssl есть" || bad "нет openssl (нужен для генерации секретов)"
command -v age >/dev/null && ok "age есть" || warn "нет age на хосте (нужен для расшифровки копий при восстановлении: apt install age)"
[ "$FAIL" = 0 ] && echo PREFLIGHT_OK || { echo PREFLIGHT_FAILED; exit 1; }
