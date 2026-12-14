"""Настройки IT-HONA FINANCE. Все секреты — только из переменных окружения."""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _from_file(name: str) -> str | None:
    """Секрет Docker (`/run/secrets/...`): переменная NAME_FILE указывает на файл со значением."""
    path = os.environ.get(name + "_FILE")
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        return fh.read().strip()


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name)
    if value is None:
        value = _from_file(name)
    if value is None:
        value = default
    if value is None:
        raise ImproperlyConfigured(f"Не задана переменная окружения {name}")
    return value


def env_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, "1" if default else "0").lower() in {"1", "true", "yes"}


DEBUG = env_bool("DJANGO_DEBUG", True)
SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-not-a-secret" if DEBUG else None)
ALLOWED_HOSTS = [h for h in env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",") if h]

# 2FA обязательна для всех (решение директора №9). Отключается только в отладке.
MFA_REQUIRED = env_bool("MFA_REQUIRED", True)
if not DEBUG and not MFA_REQUIRED:
    raise ImproperlyConfigured("MFA_REQUIRED нельзя отключить при DJANGO_DEBUG=0")


def discover_apps() -> list[str]:
    """Модули подключаются автоматически: каталог backend/apps/<module>/apps.py."""
    apps_dir = BASE_DIR / "apps"
    return sorted(f"apps.{p.name}" for p in apps_dir.iterdir() if (p / "apps.py").exists())


INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "rest_framework",
    "drf_spectacular",
    *discover_apps(),
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.identity.middleware.SessionGuardMiddleware",
    "apps.identity.middleware.AnonymousRateLimitMiddleware",
    "apps.core.middleware.RequestContextMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
TEMPLATES: list = []

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("DB_NAME", "fin_dev"),
        "USER": env("DB_USER", "fin_owner"),
        "PASSWORD": env("DB_PASSWORD", "devonly" if DEBUG else ""),
        "HOST": env("DB_HOST", "127.0.0.1"),
        "PORT": env("DB_PORT", "5432"),
        "TEST": {"NAME": f"test_fin_{env('TEST_DB_SUFFIX', 'local')}"},
    }
}
# Роль приложения (NOSUPERUSER, NOBYPASSRLS).
# DB_APP_ROLE_LOGIN=0 (разработка, тесты): соединение идёт владельцем схемы, а внутри транзакции
#   запроса выполняется SET LOCAL ROLE fin_app.
# DB_APP_ROLE_LOGIN=1 (production — обязательно): приложение соединяется самой ролью приложения
#   (DB_APP_USER/DB_APP_PASSWORD) и не может обойти RLS даже в коде, забывшем контекст. Миграции
#   выполняет роль-владелец через отдельный псевдоним: manage.py migrate --database owner.
# Окружение (STAGE 3 §14): development, staging, production. Имя базы обязано совпадать с окружением
# (fin_staging, fin_production), а метка fin.env самой базы проверяется командой check_db_security:
# процесс staging не стартует против базы production и наоборот.
FIN_ENV = env("FIN_ENV", "development")
if FIN_ENV not in {"development", "staging", "production"}:
    raise ImproperlyConfigured("FIN_ENV должен быть development, staging или production")
if FIN_ENV != "development" and DATABASES["default"]["NAME"] != f"fin_{FIN_ENV}":
    raise ImproperlyConfigured(f"FIN_ENV={FIN_ENV}: база должна называться fin_{FIN_ENV}")
if FIN_ENV != "development" and DEBUG:
    raise ImproperlyConfigured(f"FIN_ENV={FIN_ENV}: DJANGO_DEBUG должен быть 0")

DB_APP_ROLE = env("DB_APP_ROLE", "fin_app")
DB_APP_ROLE_LOGIN = env_bool("DB_APP_ROLE_LOGIN", not DEBUG)
if not DEBUG and not DB_APP_ROLE_LOGIN:
    raise ImproperlyConfigured("DB_APP_ROLE_LOGIN нельзя отключить при DJANGO_DEBUG=0")

# R-93 / STAGE 3: разделение полномочий процессов. FIN_PROCESS_ROLE определяет, какие учётные данные БД
# получает процесс:
#   web     — веб-приложение: только роль приложения (DB_APP_USER, обычно fin_app). Учётных данных владельца
#             схемы и миграций у процесса НЕТ: при их наличии в окружении процесс не стартует.
#   worker  — Celery: отдельная учётная запись (fin_worker), работающая с правами роли приложения
#             (DB_APP_SET_ROLE=fin_app); владельца тоже нет.
#   migrate — миграции: только владелец (fin_migrate с DB_SET_ROLE=fin_owner), без веб-трафика.
#   maint   — служебные команды (сброс 2FA директора, ротация ключа): fin_maint, псевдоним default — с правами
#             приложения, псевдоним owner — с правами владельца. Запускается администратором вручную.
#   dev     — разработка и тесты (DJANGO_DEBUG=1): прежняя схема (соединение владельцем + SET ROLE fin_app).
FIN_PROCESS_ROLE = env("FIN_PROCESS_ROLE", "dev" if DEBUG else "web")
_PROCESS_ROLES = {"web", "worker", "migrate", "maint", "dev"}
if FIN_PROCESS_ROLE not in _PROCESS_ROLES:
    raise ImproperlyConfigured(f"FIN_PROCESS_ROLE должен быть одним из {sorted(_PROCESS_ROLES)}")
if not DEBUG and FIN_PROCESS_ROLE == "dev":
    raise ImproperlyConfigured("FIN_PROCESS_ROLE=dev допустим только при DJANGO_DEBUG=1")
# Переменные, которых не должно быть в окружении веб-процесса и Celery (пароли владельца, миграций, суперпользователя).
# R93-F1: переменные libpq тоже дают процессу чужие учётные данные (psycopg читает их сам).
PRIVILEGED_DB_SECRETS = ("DB_PASSWORD", "DB_OWNER_PASSWORD", "DB_MIGRATE_PASSWORD", "POSTGRES_PASSWORD",
                         "PGPASSWORD", "PGPASSFILE", "PGSERVICEFILE")


def _set_role_options(role: str | None) -> dict:
    # Роль задаётся при установке соединения: current_user = role, session_user = учётная запись процесса.
    return {"OPTIONS": {"options": f"-c role={role}"}} if role else {}


if FIN_PROCESS_ROLE in {"web", "worker"}:
    leaked = [n for n in PRIVILEGED_DB_SECRETS if os.environ.get(n) or os.environ.get(n + "_FILE")]
    if leaked:
        raise ImproperlyConfigured(
            f"FIN_PROCESS_ROLE={FIN_PROCESS_ROLE}: в окружении есть учётные данные владельца/миграций {leaked} — "
            "процессу приложения они не выдаются (R-93)"
        )
    DATABASES["default"] = {
        **DATABASES["default"],
        "USER": env("DB_APP_USER", DB_APP_ROLE),
        "PASSWORD": env("DB_APP_PASSWORD"),
        **_set_role_options(os.environ.get("DB_APP_SET_ROLE")),
    }
elif FIN_PROCESS_ROLE in {"migrate", "maint"} and not DATABASES["default"]["PASSWORD"]:
    raise ImproperlyConfigured(f"FIN_PROCESS_ROLE={FIN_PROCESS_ROLE}: не задан DB_PASSWORD (или DB_PASSWORD_FILE)")
elif FIN_PROCESS_ROLE == "migrate":
    DATABASES["default"] = {**DATABASES["default"], **_set_role_options(os.environ.get("DB_SET_ROLE"))}
    DATABASES["owner"] = {**DATABASES["default"], "TEST": {"MIRROR": "default"}}
elif FIN_PROCESS_ROLE == "maint":
    owner = {**DATABASES["default"], **_set_role_options(os.environ.get("DB_SET_ROLE"))}
    DATABASES["owner"] = {**owner, "TEST": {"MIRROR": "default"}}
    DATABASES["default"] = {
        **DATABASES["default"],
        "USER": env("DB_APP_USER", env("DB_USER", DB_APP_ROLE)),
        "PASSWORD": env("DB_APP_PASSWORD", env("DB_PASSWORD", "")),
        **_set_role_options(os.environ.get("DB_APP_SET_ROLE", DB_APP_ROLE)),
    }
elif DB_APP_ROLE_LOGIN:
    # dev с DB_APP_ROLE_LOGIN=1 (прежняя схема; только при DJANGO_DEBUG=1).
    DATABASES["owner"] = {**DATABASES["default"], "TEST": {"MIRROR": "default"}}
    DATABASES["default"] = {
        **DATABASES["default"],
        "USER": env("DB_APP_USER", DB_APP_ROLE),
        "PASSWORD": env("DB_APP_PASSWORD"),
    }

AUTH_USER_MODEL = "identity.User"
AUTHENTICATION_BACKENDS = ["apps.identity.backends.FinBackend"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_AGE = 60 * 60 * 12
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
if not DEBUG:
    # Production: только HTTPS. TLS завершает Nginx и передаёт X-Forwarded-Proto.
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    # TLS завершает Nginx: он сам перенаправляет HTTP→HTTPS и передаёт X-Forwarded-Proto. Внутри сети
    # контейнеров (порт backend наружу не публикуется) серверный рендеринг frontend и проверка живости
    # обращаются к backend по http://backend:8000 — редирект там ломал бы /healthz и SSR.
    # По умолчанию включено; в docker-compose.prod.yml отключается явно (DJANGO_SECURE_SSL_REDIRECT=0).
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", True)
    SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- Сессии и второй фактор -------------------------------------------------------------------
SESSION_IDLE_TIMEOUT = int(env("SESSION_IDLE_TIMEOUT", "1800"))  # секунд бездействия до выхода
# D-42: допустимое опережение часов приложения над часами БД при отметке активности сессии (секунд).
# Время позже now() БД + допуск обрезается в функции БД; значение фиксируется миграцией identity/0008.
SESSION_CLOCK_SKEW_TOLERANCE = int(env("SESSION_CLOCK_SKEW_TOLERANCE", "120"))
MFA_FRESH_SECONDS = int(env("MFA_FRESH_SECONDS", "300"))  # «свежесть» кода для чувствительных команд
# Ключ шифрования секретов TOTP (Fernet). В production обязателен и хранится вне Git и вне БД.
if DEBUG:
    import base64
    import hashlib

    _dev_mfa_key = base64.urlsafe_b64encode(hashlib.sha256(SECRET_KEY.encode()).digest()).decode()
    MFA_ENCRYPTION_KEY = env("MFA_ENCRYPTION_KEY", _dev_mfa_key)
else:
    MFA_ENCRYPTION_KEY = env("MFA_ENCRYPTION_KEY")

# Прежние ключи (через запятую) — только на время ротации: manage.py rotate_mfa_key --apply.
MFA_ENCRYPTION_KEYS_OLD = [k.strip() for k in env("MFA_ENCRYPTION_KEYS_OLD", "").split(",") if k.strip()]

# Каталог резервных копий (infra/backup/backup.sh). Пусто — копий на этом узле нет: проверки,
# требующие свежей копии (замена источника остатков), отказывают.
BACKUP_DIR = env("BACKUP_DIR", "")

# --- Уведомления ------------------------------------------------------------------------------
# Telegram выключен по умолчанию: включение — отдельное решение директора (внешний сервис).
NOTIFY_TELEGRAM_ENABLED = env_bool("NOTIFY_TELEGRAM_ENABLED", False)
# Адрес платформы для ссылок в уведомлениях (без сумм и остатков в самом сообщении).
PLATFORM_URL = env("PLATFORM_URL", "")

# --- Ограничение частоты ----------------------------------------------------------------------
LOGIN_RATE_WINDOW = 900  # секунд
LOGIN_RATE_PER_IP = 20  # неудачных входов с одного адреса за окно
LOGIN_FAILURES_PER_ACCOUNT = 5  # неудачных входов в одну учётную запись за окно
MFA_FAILURES_LIMIT = 5  # неверных кодов второго фактора за окно
MFA_LOCK_WINDOW = 900
# Анонимные запросы к API ограничиваются до проверки прав (иначе отказ 401/403 обходил бы троттлинг).
# В разработке и тестах предел высокий (обходы всех маршрутов тест-стражами); в production — 120 в минуту.
ANON_API_RATE_LIMIT = int(env("ANON_API_RATE_LIMIT", "5000" if DEBUG else "120"))  # запросов с адреса за окно
ANON_API_RATE_WINDOW = 60
# Сколько доверенных прокси стоит перед приложением (0 — X-Forwarded-For игнорируется).
TRUSTED_PROXY_COUNT = int(env("TRUSTED_PROXY_COUNT", "0"))

# --- Аварийное восстановление доступа директора (manage.py recover_ceo_access) -----------------
# Хранится только SHA-256 офлайн-ключа; сам ключ лежит у директора вне сервера.
CEO_RECOVERY_KEY_HASH = env("CEO_RECOVERY_KEY_HASH", "")
CEO_RECOVERY_COOLDOWN_HOURS = int(env("CEO_RECOVERY_COOLDOWN_HOURS", "24"))

LANGUAGE_CODE = "ru"
LANGUAGES = [("ru", "Русский"), ("en", "English"), ("tg", "Тоҷикӣ")]
USE_I18N = True
USE_TZ = True
TIME_ZONE = "UTC"
BUSINESS_TIME_ZONE = "Asia/Dushanbe"
BASE_CURRENCY = "TJS"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    # Запрет по умолчанию: каждый view обязан явно объявить permission_classes.
    "DEFAULT_PERMISSION_CLASSES": ["apps.identity.permissions.DenyByDefault"],
    "DEFAULT_RENDERER_CLASSES": ["apps.core.renderers.MoneySafeJSONRenderer"],  # Decimal → строка, не float
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "apps.core.api_errors.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "COERCE_DECIMAL_TO_STRING": True,
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {"anon": env("API_RATE_ANON", "60/min"), "user": env("API_RATE_USER", "600/min")},
    "NUM_PROXIES": TRUSTED_PROXY_COUNT,
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}
# Проверка схемы OpenAPI выполняется отдельной командой (spectacular --validate), не в check --deploy.
SPECTACULAR_SETTINGS = {"TITLE": "IT-HONA FINANCE API", "VERSION": "1.0.0", "ENABLE_DJANGO_DEPLOY_CHECK": False}

# --- Документы ---------------------------------------------------------------------------------
DOCUMENTS_STORAGE = env("DOCUMENTS_STORAGE", "local")  # local | s3 (S3-совместимое, клиент задаётся при развёртывании)
DOCUMENTS_ROOT = env("DOCUMENTS_ROOT", str(BASE_DIR / "var" / "documents"))
DOCUMENTS_S3_BUCKET = env("DOCUMENTS_S3_BUCKET", "")
DOCUMENTS_MAX_BYTES = int(env("DOCUMENTS_MAX_BYTES", str(20 * 1024 * 1024)))
DOCUMENTS_SCANNER = env("DOCUMENTS_SCANNER", "null")  # null | clamd
DOCUMENTS_CLAMD_HOST = env("DOCUMENTS_CLAMD_HOST", "127.0.0.1")
DOCUMENTS_CLAMD_PORT = int(env("DOCUMENTS_CLAMD_PORT", "3310"))
# Отказ в загрузке, если антивирус не настроен или недоступен. В production включён по умолчанию.
DOCUMENTS_SCAN_FAIL_CLOSED = env_bool("DOCUMENTS_SCAN_FAIL_CLOSED", not DEBUG)
DOCUMENTS_LINK_TTL_SECONDS = int(env("DOCUMENTS_LINK_TTL_SECONDS", "60"))

REDIS_URL = env("REDIS_URL", "redis://127.0.0.1:6379/0")
# Кеш: счётчики ограничения частоты. В разработке и тестах — память процесса (Redis не обязателен),
# в production — Redis (общий для всех процессов).
if env("CACHE_BACKEND", "locmem" if DEBUG else "redis") == "redis":
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TIMEZONE = BUSINESS_TIME_ZONE
CELERY_TASK_ACKS_LATE = True


def discover_beat_schedule() -> dict:
    """Расписание celery-beat собирается из apps/<module>/schedule.py (BEAT_SCHEDULE) — общий файл не правят.

    Задача модуля сама открывает служебный контекст (rls.SYSTEM_ROLE);
    список компаний — core.selectors.system_company_ids().
    """
    import importlib

    merged = {}
    for app in discover_apps():
        if (BASE_DIR / "apps" / app.split(".")[1] / "schedule.py").exists():
            for name, entry in getattr(importlib.import_module(f"{app}.schedule"), "BEAT_SCHEDULE", {}).items():
                if name in merged:
                    raise ImproperlyConfigured(f"Повтор имени задачи расписания: {name}")
                merged[name] = entry
    return merged


CELERY_BEAT_SCHEDULE = discover_beat_schedule()
