#!/usr/bin/env bash
# Обновление STAGING до проверенного коммита (§28): update-staging.sh <SHA>
#  1) SHA существует и входит в разрешённую ветку (FIN_ALLOWED_BRANCH, по умолчанию origin/develop);
#  2) GitHub Actions для SHA успешны (gh или GITHUB_TOKEN; иначе — ручное подтверждение CI_CONFIRMED);
#  3) список новых миграций и признак их обратимости — показывается до применения;
#  4) резервная копия ДО обновления (без неё обновление не идёт);
#  5) сборка, миграции, запуск, healthcheck, сверка отпечатка базы (db_fingerprint: обороты книги, баланс проводок, счётчики).
# Откат — rollback.sh (без обещаний: необратимые миграции откатываются только восстановлением копии).
source "$(dirname "$0")/common.sh"; require_staging_env
SHA="${1:?укажите полный SHA проверенного коммита}"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die "нужен полный 40-символьный SHA"
BR="${FIN_ALLOWED_BRANCH:-origin/develop}"
git -C "$REPO_DIR" fetch --quiet origin
git -C "$REPO_DIR" cat-file -e "$SHA^{commit}" || die "коммит $SHA не найден"
git -C "$REPO_DIR" merge-base --is-ancestor "$SHA" "$BR" || die "$SHA не входит в $BR"
git -C "$REPO_DIR" diff --quiet || die "незакоммиченные изменения в рабочей копии"
CUR="$(cat /var/lib/itfin-staging/installed_sha 2>/dev/null || git -C "$REPO_DIR" rev-parse HEAD)"
log "текущая версия: $CUR → новая: $SHA"
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
  repo="$(git -C "$REPO_DIR" remote get-url origin | sed -E 's#.*github.com[:/]##; s#\.git$##')"
  bad=$(gh api "repos/$repo/commits/$SHA/check-runs?per_page=100" --jq '[.check_runs[]|select(.conclusion!="success" and .conclusion!="skipped")]|length')
  total=$(gh api "repos/$repo/commits/$SHA/check-runs?per_page=100" --jq '.total_count')
  [ "$total" -gt 0 ] && [ "$bad" = 0 ] || die "CI для $SHA не зелёный (проверок: $total, неуспешных: $bad)"
  log "CI: $total проверок успешны"
else
  confirm CI_CONFIRMED "Нет доступа к GitHub API: подтвердите, что все GitHub Actions для $SHA успешны (ссылка на прогон — в журнал обновлений)"
fi
log "новые миграции:"
git -C "$REPO_DIR" diff --name-only --diff-filter=A "$CUR" "$SHA" -- 'backend/apps/*/migrations/*.py' | tee /tmp/itfin-new-migrations.txt
irrev=0
while read -r m; do [ -n "$m" ] || continue
  if git -C "$REPO_DIR" show "$SHA:$m" | grep -qE 'RunPython\([^)]*\)$|RunPython\([a-z_]+\)|RunSQL\([^,]*\)$'; then
    log "  ВНИМАНИЕ: возможно необратима (RunPython/RunSQL без обратной операции): $m"; irrev=1; fi
done < /tmp/itfin-new-migrations.txt
[ "$irrev" = 0 ] || confirm IRREVERSIBLE "Есть миграции без обратной операции: откат только восстановлением копии"
bash "$STAGING_DIR/backup.sh" ${FIN_BACKUP_TARGET:+--export} | tail -1 | tee /tmp/itfin-pre-update-backup.txt
grep -q BACKUP_OK /tmp/itfin-pre-update-backup.txt || die "копия перед обновлением не создана — обновление остановлено"
FP=/var/lib/itfin-staging/fingerprint-before-$SHA.json
"${COMPOSE[@]}" run --rm -T migrate python manage.py db_fingerprint > "$FP" || die "не снят отпечаток главной книги до обновления"
git -C "$REPO_DIR" checkout --quiet --detach "$SHA"
"${COMPOSE[@]}" build
"${COMPOSE[@]}" run --rm migrate
"${COMPOSE[@]}" up -d
bash "$STAGING_DIR/healthcheck.sh"
# Сверка: счётчики строк, обороты главной книги по счетам и сбалансированность проводок до/после.
if "${COMPOSE[@]}" run --rm -T -v "$FP:/tmp/fp.json:ro" migrate python manage.py db_fingerprint --compare /tmp/fp.json | tail -1 | grep -q FINGERPRINT_OK; then
  log "сверка главной книги и счётчиков до/после обновления: FINGERPRINT_OK"
else
  log "ОТПЕЧАТОК ИЗМЕНИЛСЯ: допустимо только если новые миграции намеренно меняют данные (проверьте список выше)"
  confirm FINGERPRINT_REVIEWED "Изменения отпечатка просмотрены и объяснены миграциями; иначе — rollback.sh"
fi
echo "$CUR" > /var/lib/itfin-staging/previous_sha; echo "$SHA" > /var/lib/itfin-staging/installed_sha
printf '%s %s -> %s backup=%s\n' "$(date -u +%FT%TZ)" "$CUR" "$SHA" "$(cut -d' ' -f2 /tmp/itfin-pre-update-backup.txt)" >> /var/lib/itfin-staging/update.log
log "UPDATE_OK $SHA"
