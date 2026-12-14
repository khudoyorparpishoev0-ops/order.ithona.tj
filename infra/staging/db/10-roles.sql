-- STAGING/PRODUCTION: роли PostgreSQL (R-93). Выполняется образом postgres один раз при пустом томе данных
-- суперпользователем кластера fin_dbadmin (его пароль — только в секрете контейнера postgres, ни одному
-- процессу приложения не выдаётся). Повторный запуск безопасен.
--   fin_owner   NOLOGIN — владелец схемы и таблиц; права получают fin_migrate и fin_maint через SET ROLE.
--   fin_migrate LOGIN   — контейнер migrate (миграции, bootstrap_company).
--   fin_app     LOGIN   — веб-процесс backend: без SUPERUSER, BYPASSRLS, CREATEDB, CREATEROLE.
--   fin_worker  LOGIN   — Celery worker/beat: права fin_app (-c role=fin_app), собственный пароль.
--   fin_maint   LOGIN   — служебные команды (сброс 2FA директора, ротация ключа MFA), запуск вручную.
--   fin_backup  LOGIN   — резервные копии: чтение (pg_read_all_data) + BYPASSRLS (pg_dump и FORCE RLS), без записи.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_owner') THEN
    CREATE ROLE fin_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_app') THEN
    CREATE ROLE fin_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_migrate') THEN
    CREATE ROLE fin_migrate LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_worker') THEN
    CREATE ROLE fin_worker LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_maint') THEN
    CREATE ROLE fin_maint LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_backup') THEN
    CREATE ROLE fin_backup LOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE; END IF;
END $$;
GRANT fin_owner TO fin_migrate;
GRANT fin_owner TO fin_maint;
GRANT fin_app TO fin_worker;
GRANT fin_app TO fin_maint;
GRANT fin_app TO fin_owner;
GRANT pg_read_all_data TO fin_backup;
SELECT format('ALTER DATABASE %I OWNER TO fin_owner', current_database()) \gexec
ALTER SCHEMA public OWNER TO fin_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO fin_app, fin_migrate, fin_worker, fin_maint, fin_backup',
              current_database()) \gexec
