"""R-93 (вариант 4): процессы приложения не получают учётных данных владельца схемы.

Настройки проверяются в отдельном интерпретаторе с заданным окружением: так проверяется ровно то,
что увидит контейнер при старте.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[3]

PROBE = r"""
import json, os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
try:
    import django
    django.setup()
    from django.conf import settings
    out = {"ok": True, "role": settings.FIN_PROCESS_ROLE,
           "aliases": sorted(settings.DATABASES),
           "default_user": settings.DATABASES["default"]["USER"],
           "default_options": settings.DATABASES["default"].get("OPTIONS", {}),
           "owner_options": settings.DATABASES.get("owner", {}).get("OPTIONS", {})}
    try:
        from apps.core.owner import owner_alias
        with owner_alias():
            out["owner_alias"] = "allowed"
    except Exception as e:
        out["owner_alias"] = type(e).__name__
except Exception as e:
    out = {"ok": False, "error": type(e).__name__, "message": str(e)}
print(json.dumps(out))
"""

BASE = {
    "DJANGO_DEBUG": "0",
    "DJANGO_SECRET_KEY": "test-only-secret-key-for-settings-probe",
    "DJANGO_ALLOWED_HOSTS": "localhost",
    "DB_NAME": "fin_probe",
    "MFA_ENCRYPTION_KEY": "probe-only-mfa-key-0123456789abcdef0123456789ab=",
}


def probe(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DB_", "DJANGO_", "FIN_", "POSTGRES_", "PG"))}
    env.update(BASE)
    env.update(extra)
    res = subprocess.run([sys.executable, "-c", PROBE], cwd=BACKEND, env=env, capture_output=True, text=True,
                         timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_web_has_no_owner_alias_and_connects_as_app_role():
    out = probe(FIN_PROCESS_ROLE="web", DB_APP_USER="fin_app", DB_APP_PASSWORD="x")
    assert out["ok"], out
    assert out["aliases"] == ["default"]
    assert out["default_user"] == "fin_app"
    assert out["owner_alias"] == "OwnerAccessForbidden"


def test_web_is_default_process_role_without_debug():
    out = probe(DB_APP_PASSWORD="x")
    assert out["ok"] and out["role"] == "web" and out["aliases"] == ["default"], out


@pytest.mark.parametrize("secret", ["DB_PASSWORD", "DB_OWNER_PASSWORD", "DB_MIGRATE_PASSWORD", "POSTGRES_PASSWORD",
                                    "PGPASSWORD", "PGPASSFILE", "PGSERVICEFILE"])  # R93-F1: переменные libpq
@pytest.mark.parametrize("role", ["web", "worker"])
def test_app_process_refuses_to_start_with_privileged_secret(role, secret, tmp_path):
    out = probe(FIN_PROCESS_ROLE=role, DB_APP_PASSWORD="x", **{secret: "leaked"})
    assert not out["ok"] and out["error"] == "ImproperlyConfigured", out
    # то же через файл секрета Docker
    f = tmp_path / "s"
    f.write_text("leaked")
    out = probe(FIN_PROCESS_ROLE=role, DB_APP_PASSWORD="x", **{secret + "_FILE": str(f)})
    assert not out["ok"] and out["error"] == "ImproperlyConfigured", out


def test_worker_uses_own_login_with_app_role_privileges():
    out = probe(FIN_PROCESS_ROLE="worker", DB_APP_USER="fin_worker", DB_APP_PASSWORD="x", DB_APP_SET_ROLE="fin_app")
    assert out["ok"], out
    assert out["aliases"] == ["default"] and out["default_user"] == "fin_worker"
    assert out["default_options"] == {"options": "-c role=fin_app"}
    assert out["owner_alias"] == "OwnerAccessForbidden"


def test_migrate_has_owner_only():
    out = probe(FIN_PROCESS_ROLE="migrate", DB_USER="fin_migrate", DB_PASSWORD="x", DB_SET_ROLE="fin_owner")
    assert out["ok"], out
    assert out["aliases"] == ["default", "owner"] and out["default_user"] == "fin_migrate"
    assert out["owner_options"] == {"options": "-c role=fin_owner"}


def test_maint_has_app_default_and_owner_alias():
    out = probe(FIN_PROCESS_ROLE="maint", DB_USER="fin_maint", DB_PASSWORD="x", DB_SET_ROLE="fin_owner")
    assert out["ok"], out
    assert out["aliases"] == ["default", "owner"]
    assert out["default_options"] == {"options": "-c role=fin_app"}
    assert out["owner_options"] == {"options": "-c role=fin_owner"}
    assert out["owner_alias"] == "allowed"


def test_migrate_and_maint_require_password():
    for role in ("migrate", "maint"):
        out = probe(FIN_PROCESS_ROLE=role, DB_USER="fin_migrate")
        assert not out["ok"] and out["error"] == "ImproperlyConfigured", out


def test_dev_process_role_forbidden_without_debug():
    out = probe(FIN_PROCESS_ROLE="dev", DB_PASSWORD="x")
    assert not out["ok"] and out["error"] == "ImproperlyConfigured", out


def test_secret_file_is_read(tmp_path):
    f = tmp_path / "pw"
    f.write_text("from-file\n")
    out = probe(FIN_PROCESS_ROLE="web", DB_APP_PASSWORD_FILE=str(f))
    assert out["ok"], out


def test_staging_requires_staging_database_name():
    bad = probe(FIN_ENV="staging", DB_NAME="fin_production", DB_APP_PASSWORD="x")
    assert not bad["ok"] and bad["error"] == "ImproperlyConfigured", bad
    good = probe(FIN_ENV="staging", DB_NAME="fin_staging", DB_APP_PASSWORD="x")
    assert good["ok"], good


def test_unknown_environment_rejected():
    out = probe(FIN_ENV="prod", DB_APP_PASSWORD="x")
    assert not out["ok"] and out["error"] == "ImproperlyConfigured", out
