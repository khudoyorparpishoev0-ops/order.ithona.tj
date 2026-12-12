#!/usr/bin/env bash
# Резервная копия IT-HONA FINANCE: PostgreSQL (pg_dump, custom format) + каталог документов.
# Всё шифруется age ПУБЛИЧНЫМ ключом: на сервере нет ключа, которым копию можно расшифровать.
# Открытые данные на диск не пишутся — только зашифрованный поток.
#
# Переменные:
#   PGDATABASE (обязательно), PGHOST/PGPORT/PGUSER/PGPASSWORD — подключение (роль с правом читать все строки:
#       владелец-суперпользователь или отдельная роль с BYPASSRLS; роль приложения fin_app не подходит)
#   BACKUP_DIR            — куда складывать копии (обязательно)
#   AGE_RECIPIENT         — публичный ключ age (age1…) или AGE_RECIPIENTS_FILE — файл с ключами
#   DOCUMENTS_ROOT        — каталог документов (необязательно; если не задан, документы не копируются)
#   AUDIT_ANCHOR_FILE     — файл внешнего якоря журнала аудита (manage.py audit_anchor export), необязательно
#   FINGERPRINT_FILE      — отпечаток базы (manage.py db_fingerprint): счётчики строк и обороты книги, необязательно
# Результат: $BACKUP_DIR/fin-backup-<UTC>/ {db.pgc.age, documents.tar.age, audit-anchor.json.age, fingerprint.json.age,
#            manifest.json, SHA256SUMS}; последняя строка вывода: BACKUP_OK <каталог>
set -euo pipefail
umask 077

: "${PGDATABASE:?задайте PGDATABASE}"
: "${BACKUP_DIR:?задайте BACKUP_DIR}"
if [ -n "${AGE_RECIPIENTS_FILE:-}" ]; then AGE_ARGS=(-R "$AGE_RECIPIENTS_FILE")
elif [ -n "${AGE_RECIPIENT:-}" ]; then AGE_ARGS=(-r "$AGE_RECIPIENT")
else echo "задайте AGE_RECIPIENT или AGE_RECIPIENTS_FILE" >&2; exit 2; fi
for tool in pg_dump age sha256sum tar; do
  command -v "$tool" >/dev/null || { echo "нет программы: $tool" >&2; exit 2; }
done

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$BACKUP_DIR/fin-backup-$STAMP"
PARTIAL="$OUT.partial"
if [ -e "$OUT" ] || [ -e "$PARTIAL" ]; then echo "копия уже существует: $OUT" >&2; exit 2; fi
mkdir -p "$PARTIAL"
SUMS="$(mktemp -d)"   # sha256 открытых данных (только хеши, без содержимого)

cleanup() {
  # Незавершённая копия удаляется: в каталоге копий остаются только целые копии.
  if [ -n "${PARTIAL:-}" ] && [ -d "$PARTIAL" ]; then
    find "$PARTIAL" -mindepth 1 -maxdepth 1 -type f -name '*.age' -delete
    find "$PARTIAL" -mindepth 1 -maxdepth 1 -type f \( -name 'manifest.json' -o -name 'SHA256SUMS' \) -delete
    rmdir "$PARTIAL" 2>/dev/null || true
  fi
  if [ -n "${SUMS:-}" ] && [ -d "$SUMS" ]; then
    find "$SUMS" -mindepth 1 -maxdepth 1 -type f -name '*.plain' -delete
    rmdir "$SUMS" 2>/dev/null || true
  fi
}
trap cleanup EXIT

# encrypt <имя>: читает открытый поток из stdin, пишет <имя>.age; sha256 открытых данных — в $SUMS/<имя>.plain
encrypt() {
  local name="$1" fifo
  fifo="$SUMS/$name.fifo"
  mkfifo "$fifo"
  sha256sum < "$fifo" | cut -d' ' -f1 > "$SUMS/$name.plain" &
  local sum_pid=$!
  tee "$fifo" | age "${AGE_ARGS[@]}" -o "$PARTIAL/$name.age"
  wait "$sum_pid"
  unlink "$fifo"
}

echo "[1/4] база данных $PGDATABASE"
pg_dump -Fc --no-owner "$PGDATABASE" | encrypt db.pgc

DOC_COUNT=0
if [ -n "${DOCUMENTS_ROOT:-}" ]; then
  echo "[2/4] документы $DOCUMENTS_ROOT"
  [ -d "$DOCUMENTS_ROOT" ] || { echo "нет каталога документов: $DOCUMENTS_ROOT" >&2; exit 2; }
  DOC_COUNT="$(find "$DOCUMENTS_ROOT" -type f | wc -l | tr -d ' ')"
  tar -C "$DOCUMENTS_ROOT" -cf - . | encrypt documents.tar
else
  echo "[2/4] документы: DOCUMENTS_ROOT не задан — пропущено"
fi

if [ -n "${AUDIT_ANCHOR_FILE:-}" ]; then
  echo "[3/4] якорь журнала аудита"
  encrypt audit-anchor.json < "$AUDIT_ANCHOR_FILE"
else
  echo "[3/4] якорь журнала аудита: не задан — пропущено"
fi

if [ -n "${FINGERPRINT_FILE:-}" ]; then
  echo "[3/4] отпечаток базы"
  encrypt fingerprint.json < "$FINGERPRINT_FILE"
fi

echo "[4/4] манифест и контрольные суммы"
{
  printf '{\n  "format": "fin-backup/1",\n  "created_at": "%s",\n  "database": "%s",\n' "$STAMP" "$PGDATABASE"
  printf '  "pg_dump": "%s",\n  "documents_count": %s,\n  "files": [' "$(pg_dump --version | tr -d '"')" "$DOC_COUNT"
  SEP=""
  for f in "$PARTIAL"/*.age; do
    name="$(basename "$f" .age)"
    printf '%s\n    {"name": "%s.age", "size": %s, "sha256": "%s", "plain_sha256": "%s"}' "$SEP" "$name" \
      "$(stat -c %s "$f")" "$(sha256sum "$f" | cut -d' ' -f1)" "$(cat "$SUMS/$name.plain")"
    SEP=","
  done
  printf '\n  ]\n}\n'
} > "$PARTIAL/manifest.json"
( cd "$PARTIAL" && sha256sum -- *.age manifest.json > SHA256SUMS )
chmod 400 "$PARTIAL"/*.age "$PARTIAL/manifest.json" "$PARTIAL/SHA256SUMS"
mv "$PARTIAL" "$OUT"
echo "BACKUP_OK $OUT"
