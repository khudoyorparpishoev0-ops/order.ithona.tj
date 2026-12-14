#!/usr/bin/env bash
# Остановка сервисов STAGING. Тома (база, документы, копии) сохраняются; `down -v` этот скрипт не делает никогда.
source "$(dirname "$0")/common.sh"
"${COMPOSE[@]}" stop
log "STOP_OK (данные сохранены)"
