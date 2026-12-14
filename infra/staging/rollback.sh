#!/usr/bin/env bash
# Откат STAGING к предыдущей версии (§29). Гарантий нет: порядок зависит от миграций.
#  Вариант 1 (код без новых миграций или все новые миграции обратимы): пересборка предыдущего SHA,
#     обратные миграции до состояния предыдущего SHA, запуск, healthcheck.
#  Вариант 2 (есть необратимые миграции или вариант 1 не прошёл): восстановление копии, снятой перед
#     обновлением (restore.sh <копия> --swap), затем пересборка предыдущего SHA.
# Финансовые операции, проведённые после обновления, при варианте 2 теряются из рабочей базы
# (остаются в сохранённой fin_staging_pre_*) — это решение принимает директор.
source "$(dirname "$0")/common.sh"; require_staging_env
PREV="$(cat /var/lib/itfin-staging/previous_sha 2>/dev/null)" || die "нет previous_sha — откатывать не к чему"
CUR="$(cat /var/lib/itfin-staging/installed_sha)"
log "откат $CUR → $PREV"
plan=$(git -C "$REPO_DIR" diff --name-only --diff-filter=A "$PREV" "$CUR" -- 'backend/apps/*/migrations/*.py')
if [ -z "$plan" ]; then log "новых миграций нет: откат только кода"; mode=code
else
  log "миграции, добавленные обновлением:"; echo "$plan"
  mode=migrations
  for m in $plan; do git -C "$REPO_DIR" show "$CUR:$m" | grep -qE 'RunPython\([^)]*\)$|RunPython\([a-z_]+\)|RunSQL\([^,]*\)$' && mode=restore; done
fi
log "режим отката: $mode"
confirm ROLLBACK "Откат STAGING к $PREV (режим $mode)"
case "$mode" in
  code) ;;
  migrations)
    # целевая миграция каждого приложения = последняя миграция в предыдущей версии
    for app in $(echo "$plan" | cut -d/ -f3 | sort -u); do
      last=$(git -C "$REPO_DIR" ls-tree --name-only "$PREV" "backend/apps/$app/migrations/" | grep -E '/[0-9]{4}_.*\.py$' | sort | tail -1 | xargs -r basename | sed 's/\.py$//')
      target="${last:-zero}"
      log "обратная миграция $app → $target"
      "${COMPOSE[@]}" run --rm migrate python manage.py migrate "$app" "$target" --database owner --noinput
    done ;;
  restore)
    b="$(tail -1 /var/lib/itfin-staging/update.log | sed -n 's/.*backup=//p')"
    [ -n "$b" ] || die "в update.log нет копии, снятой перед обновлением"
    bash "$STAGING_DIR/restore.sh" "$b" --swap ;;
esac
git -C "$REPO_DIR" checkout --quiet --detach "$PREV"
"${COMPOSE[@]}" build
"${COMPOSE[@]}" up -d
bash "$STAGING_DIR/healthcheck.sh"
echo "$PREV" > /var/lib/itfin-staging/installed_sha
log "ROLLBACK_OK $PREV (режим $mode)"
