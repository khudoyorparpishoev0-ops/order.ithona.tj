#!/usr/bin/env bash
# Проверка состояния: все сервисы healthy, проверка безопасности БД под ролью приложения, HTTPS-ответ nginx.
source "$(dirname "$0")/common.sh"
deadline=$((SECONDS + ${FIN_HEALTH_TIMEOUT:-600}))
for s in postgres redis clamav backend worker frontend nginx; do
  until [ "$(docker inspect -f '{{.State.Health.Status}}' "$("${COMPOSE[@]}" ps -q "$s")" 2>/dev/null)" = healthy ]; do
    [ $SECONDS -lt $deadline ] || { "${COMPOSE[@]}" ps; die "сервис $s не стал healthy"; }
    sleep 5
  done
  log "healthy: $s"
done
"${COMPOSE[@]}" exec -T backend python manage.py check_db_security | tail -1 | grep -q DB_SECURITY_OK || die "check_db_security не прошёл"
log "DB_SECURITY_OK (web)"
code=$(curl -sk -o /dev/null -w '%{http_code}' --resolve "${STAGING_HOSTNAME}:443:${STAGING_BIND_ADDR}" "https://${STAGING_HOSTNAME}/healthz" || true)
[ "$code" = 200 ] || die "HTTPS /healthz: $code"
log "HEALTH_OK"
