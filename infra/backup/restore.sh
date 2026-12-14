#!/usr/bin/env bash
# Восстановление копии в НОВУЮ базу данных и НОВЫЙ каталог документов (существующие не перезаписываются).
# Использование: restore.sh <каталог копии>
# Переменные:
#   AGE_IDENTITY_FILE      — файл с секретным ключом age (хранится вне сервера, приносится на время восстановления)
#   TARGET_DB              — имя новой базы (не должна существовать)
#   DOCUMENTS_RESTORE_ROOT — новый каталог документов (не должен существовать или должен быть пуст); необязательно
#   PGHOST/PGPORT/PGUSER/PGPASSWORD — подключение ролью-владельцем (роли fin_owner и fin_app должны существовать)
#   RESTORE_ROLE           — необязательно: владелец новой базы и объектов (createdb -O, pg_restore --role), напр. fin_owner
# После восстановления сверяет каждый файл документов с sha256 из таблицы documents_stored_file.
# Последняя строка вывода: RESTORE_OK <база> files_checked=<n>
set -euo pipefail
umask 077
DIR="${1:?укажите каталог копии}"
: "${AGE_IDENTITY_FILE:?задайте AGE_IDENTITY_FILE}"
: "${TARGET_DB:?задайте TARGET_DB}"
HERE="$(cd "$(dirname "$0")" && pwd)"
fail() { echo "RESTORE_FAILED: $1" >&2; exit 1; }

case "$TARGET_DB" in *[!A-Za-z0-9_]*) fail "недопустимое имя базы: $TARGET_DB" ;; esac

echo "[1/4] проверка копии"
AGE_IDENTITY_FILE="$AGE_IDENTITY_FILE" "$HERE/verify.sh" "$DIR"

if psql -X -At -d postgres -c "SELECT 1 FROM pg_database WHERE datname = '$TARGET_DB'" | grep -q 1; then
  fail "база $TARGET_DB уже существует — восстановление только в новую базу"
fi
if [ -n "${DOCUMENTS_RESTORE_ROOT:-}" ] && [ -d "$DOCUMENTS_RESTORE_ROOT" ] \
   && [ -n "$(ls -A "$DOCUMENTS_RESTORE_ROOT")" ]; then
  fail "каталог $DOCUMENTS_RESTORE_ROOT не пуст"
fi

echo "[2/4] база данных → $TARGET_DB"
ROLE_ARGS=(); OWNER_ARGS=()
if [ -n "${RESTORE_ROLE:-}" ]; then ROLE_ARGS=(--role="$RESTORE_ROLE"); OWNER_ARGS=(-O "$RESTORE_ROLE"); fi
createdb "${OWNER_ARGS[@]}" "$TARGET_DB"
age -d -i "$AGE_IDENTITY_FILE" "$DIR/db.pgc.age" | pg_restore --no-owner "${ROLE_ARGS[@]}" --exit-on-error -d "$TARGET_DB"

CHECKED=0
if [ -n "${DOCUMENTS_RESTORE_ROOT:-}" ] && [ -f "$DIR/documents.tar.age" ]; then
  echo "[3/4] документы → $DOCUMENTS_RESTORE_ROOT"
  mkdir -p "$DOCUMENTS_RESTORE_ROOT"
  age -d -i "$AGE_IDENTITY_FILE" "$DIR/documents.tar.age" | tar -C "$DOCUMENTS_RESTORE_ROOT" -xf -
  echo "[4/4] сверка документов с базой"
  while IFS='|' read -r key sum; do
    [ -n "$key" ] || continue
    [ -f "$DOCUMENTS_RESTORE_ROOT/$key" ] || fail "нет файла документа $key"
    [ "$(sha256sum "$DOCUMENTS_RESTORE_ROOT/$key" | cut -d' ' -f1)" = "$sum" ] \
      || fail "документ $key не совпадает с контрольной суммой в базе"
    CHECKED=$((CHECKED + 1))
  done < <(psql -X -At -d "$TARGET_DB" -c "SELECT storage_key || '|' || sha256 FROM documents_stored_file ORDER BY 1")
else
  echo "[3/4] документы: пропущено"
fi
echo "RESTORE_OK $TARGET_DB files_checked=$CHECKED"
