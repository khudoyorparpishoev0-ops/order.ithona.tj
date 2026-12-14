#!/bin/sh
# Первичная инициализация контейнера postgres: пароль роли приложения из секрета сервера (.env.prod).
# Выполняется образом postgres один раз при пустом томе данных. Пароль в Git не хранится.
set -eu
if [ -z "${FIN_APP_PASSWORD:-}" ]; then
  echo "FIN_APP_PASSWORD не задан: роль fin_app останется без пароля, приложение не соединится" >&2
  exit 1
fi
psql -v ON_ERROR_STOP=1 -v pw="$FIN_APP_PASSWORD" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
ALTER ROLE fin_app PASSWORD :'pw';
SQL
# Метка окружения базы: check_db_security сверяет её с FIN_ENV процесса (staging не подключится к production).
: "${FIN_ENV:?задайте FIN_ENV (development/staging/production)}"
psql -v ON_ERROR_STOP=1 -v env="$FIN_ENV" -v db="$POSTGRES_DB" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
ALTER DATABASE :"db" SET fin.env = :'env';
SQL
