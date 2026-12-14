#!/bin/sh
# Пароли ролей из секретов Docker (/run/secrets/*). Выполняется образом postgres один раз при пустом томе.
# Значения не печатаются. Без любого из секретов инициализация останавливается.
set -eu
for r in app migrate worker maint backup; do
  f="/run/secrets/db_${r}_password"
  [ -s "$f" ] || { echo "нет секрета $f" >&2; exit 1; }
  # Переменные psql (:'pw') подставляются только в тексте со стандартного ввода, не в -c.
  psql -v ON_ERROR_STOP=1 -v pw="$(cat "$f")" -v role="fin_${r}" --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" >/dev/null <<'SQL'
ALTER ROLE :"role" PASSWORD :'pw';
SQL
done
# Метка окружения базы (защита от подключения staging к будущей production-базе и наоборот):
# check_db_security сверяет её с FIN_ENV процесса.
: "${FIN_ENV:?задайте FIN_ENV (staging или production)}"
psql -v ON_ERROR_STOP=1 -v env="$FIN_ENV" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" >/dev/null <<'SQL'
SELECT format('ALTER DATABASE %I SET fin.env = %L', current_database(), :'env') \gexec
SQL
echo "role passwords and fin.env set"
