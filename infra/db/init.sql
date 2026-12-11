-- Инициализация кластера PostgreSQL (выполняется администратором один раз, вне миграций).
-- Пароли задаются при развёртывании из хранилища секретов, в Git не хранятся.
-- fin_owner — владелец схемы, только миграции. fin_app — роль приложения: без SUPERUSER и BYPASSRLS.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_owner') THEN
    CREATE ROLE fin_owner LOGIN NOSUPERUSER CREATEDB CREATEROLE;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fin_app') THEN
    CREATE ROLE fin_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
END $$;
GRANT fin_app TO fin_owner;  -- владелец может выполнять SET ROLE fin_app (разработка, миграции)
-- \password fin_owner
-- \password fin_app
