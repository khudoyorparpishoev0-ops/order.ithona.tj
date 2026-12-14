#!/usr/bin/env bash
# Первичная установка STAGING на подготовленной ВМ (после preflight.sh). Повторный запуск безопасен:
# образы пересобираются, миграции применяются только новые, секреты и данные не трогаются.
# Не открывает сервер в интернет: nginx слушает только STAGING_BIND_ADDR.
source "$(dirname "$0")/common.sh"
bash "$STAGING_DIR/preflight.sh" || [ "${FIN_PREFLIGHT_WARN_ONLY:-}" = 1 ] || die "preflight не пройден (FIN_PREFLIGHT_WARN_ONLY=1 — продолжить под вашу ответственность)"
[ -d "$FIN_SECRETS_DIR" ] || bash "$STAGING_DIR/gen-secrets.sh"
[ -s "$FIN_SECRETS_DIR/backup_age_recipients" ] || die "нет публичного ключа age: $FIN_SECRETS_DIR/backup_age_recipients"
require_staging_env
SHA="$(git -C "$REPO_DIR" rev-parse HEAD)"; log "версия: $SHA"
git -C "$REPO_DIR" diff --quiet && git -C "$REPO_DIR" diff --cached --quiet || die "в рабочей копии есть незакоммиченные изменения — устанавливается только проверенный коммит"
"${COMPOSE[@]}" config -q
"${COMPOSE[@]}" build
"${COMPOSE[@]}" up -d postgres redis clamav
"${COMPOSE[@]}" run --rm migrate
"${COMPOSE[@]}" up -d
bash "$STAGING_DIR/healthcheck.sh"
mkdir -p /var/lib/itfin-staging && echo "$SHA" > /var/lib/itfin-staging/installed_sha
log "INSTALL_OK $SHA"
log "Далее: создать тестовую компанию и директора — раздел 11 инструкции (maint bootstrap_company)."
