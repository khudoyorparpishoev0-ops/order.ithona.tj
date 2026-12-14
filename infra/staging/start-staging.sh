#!/usr/bin/env bash
# Запуск всех сервисов STAGING (данные и секреты не меняются).
source "$(dirname "$0")/common.sh"; require_staging_env
"${COMPOSE[@]}" up -d
bash "$STAGING_DIR/healthcheck.sh"
