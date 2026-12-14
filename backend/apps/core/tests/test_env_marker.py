"""STAGE 3 §14: check_db_security сверяет метку базы fin.env с FIN_ENV процесса."""
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import override_settings

pytestmark = pytest.mark.django_db


@override_settings(FIN_ENV="staging")
def test_database_without_matching_env_marker_is_rejected():
    with connection.cursor() as cur:
        cur.execute("SELECT set_config('fin.env', 'production', false)")
    with pytest.raises(CommandError, match="fin.env"):
        call_command("check_db_security")


@override_settings(FIN_ENV="staging")
def test_matching_env_marker_passes_env_check(capsys):
    with connection.cursor() as cur:
        cur.execute("SELECT set_config('fin.env', 'staging', false)")
    try:
        call_command("check_db_security")
    except CommandError as e:  # прочие проверки (роль соединения в режиме разработки) — не предмет теста
        assert "fin.env" not in str(e)
