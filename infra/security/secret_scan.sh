#!/usr/bin/env bash
# Поиск секретов в отслеживаемых файлах Git. Запуск: infra/security/secret_scan.sh [каталог репозитория]
# Код возврата 1 — найдено подозрительное. Исключения — только в infra/security/secret_scan.allow
# (регулярное выражение на строку «путь:содержимое»), каждое с пояснением.
set -euo pipefail
cd "${1:-$(git rev-parse --show-toplevel)}"
allow="infra/security/secret_scan.allow"

patterns=(
  '-----BEGIN (RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY'
  'AKIA[0-9A-Z]{16}'
  'AGE-SECRET-KEY-1[0-9A-Z]{40,}'
  'gh[pousr]_[A-Za-z0-9]{36,}'
  'sk-[A-Za-z0-9_-]{32,}'
  'xox[baprs]-[A-Za-z0-9-]{10,}'
  '[0-9]{8,10}:AA[A-Za-z0-9_-]{33}'
)
# Общий шаблон «имя = "значение"» даёт ложные срабатывания на вымышленных учётных данных тестов,
# поэтому применяется только к нетестовому коду. Точные шаблоны ключей выше проверяют весь репозиторий.
generic='(password|passwd|secret|token|api_?key)[A-Za-z_]*["'"'"']?[[:space:]]*[:=][[:space:]]*["'"'"'][^"'"'"'$ {<]{12,}["'"'"']'
test_paths=(':!tests' ':!*/tests/*' ':!*conftest.py' ':!frontend/mock' ':!frontend/scripts/e2e-*' ':!frontend/messages')

found=0
for pattern in "${patterns[@]}" "$generic"; do
  extra=()
  [[ "$pattern" == "$generic" ]] && extra=("${test_paths[@]}")
  hits=$(git grep -nIiE -e "$pattern" -- . ':!*.lock' ':!*package-lock.json' ':!infra/security/secret_scan.sh' \
         "${extra[@]}" || true)
  if [[ -n "$hits" && -s "$allow" ]]; then
    hits=$(printf '%s\n' "$hits" | grep -vEf <(grep -vE '^\s*(#|$)' "$allow") || true)
  fi
  if [[ -n "$hits" ]]; then
    printf '%s\n' "$hits" | cut -c1-160
    found=1
  fi
done

# Файлы, которым в репозитории не место.
bad=$(git ls-files | grep -E '(^|/)\.env(\.[a-z]+)?$|\.pem$|\.key$|\.p12$|\.pfx$|id_rsa|\.age$' | grep -vE '\.env\.example$' || true)
if [[ -n "$bad" ]]; then printf 'запрещённый файл: %s\n' $bad; found=1; fi

if [[ $found -eq 0 ]]; then echo "SECRET_SCAN_OK"; else echo "SECRET_SCAN_FAILED"; exit 1; fi
