"""Замена источника остатков принимает только настоящую резервную копию `infra/backup/backup.sh` (решение №4).

Копия тестовой базы создаётся настоящим скриптом; ключи age — временные, в Git не попадают.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from django.conf import settings as dj_settings
from django.db import connection

from apps.ledger.backup_check import verify_backup
from apps.ledger.exceptions import BackupNotVerified
from apps.ledger.services import opening_source_state
from apps.ledger.tests.test_opening import history, provisional, switch
from apps.treasury.tests.conftest import acc  # noqa: F401

SCRIPT = Path(dj_settings.BASE_DIR).parent / "infra" / "backup" / "backup.sh"
pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not shutil.which("age") or not shutil.which("pg_dump"), reason="нужны age и pg_dump"),
]


def real_backup(tmp_path) -> str:
    key_file = tmp_path / "age.key"
    out = subprocess.run(["age-keygen", "-o", str(key_file)], capture_output=True, text=True, check=True)
    recipient = (out.stderr + out.stdout).split("age1", 1)[1].split()[0]
    cfg = connection.settings_dict
    env = {**os.environ, "PGHOST": cfg["HOST"], "PGPORT": str(cfg["PORT"]), "PGUSER": cfg["USER"],
           "PGPASSWORD": cfg["PASSWORD"], "PGDATABASE": cfg["NAME"], "BACKUP_DIR": str(tmp_path / "store"),
           "AGE_RECIPIENT": "age1" + recipient}
    (tmp_path / "store").mkdir()
    done = subprocess.run([str(SCRIPT)], env=env, capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr
    last = done.stdout.strip().splitlines()[-1]
    assert last.startswith("BACKUP_OK ")
    return Path(last.split(" ", 1)[1]).name


def test_switch_accepts_real_backup_and_rejects_tampered(tmp_path, settings, company, ceo, users, acc):  # noqa: F811
    name = real_backup(tmp_path)
    settings.BACKUP_DIR = str(tmp_path / "store")  # та же настройка, что читает config/settings.py
    info = verify_backup(name)
    assert "db.pgc.age" in info["files"] and info["reference"] == name

    provisional(ceo, company, acc.office)
    # подделанная копия: дамп изменён после создания манифеста — замена отклоняется, учёт не тронут
    forged = tmp_path / "store" / "fin-backup-forged"
    shutil.copytree(tmp_path / "store" / name, forged)
    dump = forged / "db.pgc.age"
    dump.chmod(0o600)
    with dump.open("ab") as f:
        f.write(b"x")
    with pytest.raises(BackupNotVerified):
        switch(ceo, company, history(acc.office), backup_reference="fin-backup-forged")
    with pytest.raises(BackupNotVerified):  # манифест подправлен под подделку, но относится к другой базе
        other = tmp_path / "store" / "fin-backup-other"
        shutil.copytree(tmp_path / "store" / name, other)
        manifest = other / "manifest.json"
        manifest.chmod(0o600)
        manifest.write_text(manifest.read_text().replace(connection.settings_dict["NAME"], "another_db"))
        switch(ceo, company, history(acc.office), backup_reference="fin-backup-other")
    assert opening_source_state(company.pk)["mode"] == "PROVISIONAL"

    source = switch(ceo, company, history(acc.office), backup_reference=name)
    assert source.mode == "HISTORICAL"
    assert opening_source_state(company.pk)["invariant_ok"] is True
