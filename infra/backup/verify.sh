#!/usr/bin/env bash
# Проверка целостности копии. Использование: verify.sh <каталог копии>
# Без ключа: контрольные суммы зашифрованных файлов и состав манифеста.
# С ключом (AGE_IDENTITY_FILE): дополнительно расшифровка, сверка sha256 открытых данных,
# чтение оглавления дампа (pg_restore --list) и архива документов (tar -t).
set -euo pipefail
DIR="${1:?укажите каталог копии}"
fail() { echo "VERIFY_FAILED: $1" >&2; exit 1; }

[ -f "$DIR/manifest.json" ] && [ -f "$DIR/SHA256SUMS" ] || fail "нет manifest.json или SHA256SUMS"
( cd "$DIR" && sha256sum --quiet -c SHA256SUMS ) || fail "контрольные суммы не совпали"
grep -q '"format": "fin-backup/1"' "$DIR/manifest.json" || fail "неизвестный формат манифеста"
[ -f "$DIR/db.pgc.age" ] || fail "в копии нет базы данных"
# каждый файл манифеста присутствует в каталоге, и в каталоге нет зашифрованных файлов вне манифеста
for name in $(grep -o '"name": "[^"]*"' "$DIR/manifest.json" | cut -d'"' -f4); do
  [ -f "$DIR/$name" ] || fail "нет файла $name"
  grep -q " $name\$" "$DIR/SHA256SUMS" || fail "файл $name не покрыт контрольной суммой"
done
for f in "$DIR"/*.age; do
  grep -q "\"name\": \"$(basename "$f")\"" "$DIR/manifest.json" || fail "файл вне манифеста: $f"
done

if [ -n "${AGE_IDENTITY_FILE:-}" ]; then
  plain_sum() { sed -n "s/.*\"name\": \"$1\".*\"plain_sha256\": \"\([0-9a-f]*\)\".*/\1/p" "$DIR/manifest.json"; }
  for f in "$DIR"/*.age; do
    name="$(basename "$f")"
    actual="$(age -d -i "$AGE_IDENTITY_FILE" "$f" | sha256sum | cut -d' ' -f1)" \
      || fail "$name не расшифровывается этим ключом"
    [ "$actual" = "$(plain_sum "$name")" ] || fail "$name — содержимое не совпадает с манифестом"
  done
  # pg_restore --list читает только оглавление; остаток потока дочитывается, чтобы age не получил SIGPIPE.
  age -d -i "$AGE_IDENTITY_FILE" "$DIR/db.pgc.age" | { pg_restore --list > /dev/null; rc=$?; cat > /dev/null; exit "$rc"; } \
    || fail "дамп базы не читается"
  if [ -f "$DIR/documents.tar.age" ]; then
    age -d -i "$AGE_IDENTITY_FILE" "$DIR/documents.tar.age" | tar -tf - > /dev/null \
      || fail "архив документов не читается"
  fi
  echo "VERIFY_OK $DIR (с расшифровкой)"
else
  echo "VERIFY_OK $DIR (без расшифровки: ключ не задан)"
fi
