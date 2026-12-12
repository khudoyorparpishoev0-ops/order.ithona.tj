"""A1-07: настоящий цикл копия → шифрование → проверка → расшифровка → восстановление → сверка.

Ключи age создаются в тесте во временном каталоге и в Git не попадают. Данные вымышленные.
"""
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import connection

from apps.audit import services as audit
from apps.core import rls
from apps.documents import services
from conftest import make_company, make_user

from .conftest import PDF, PNG

SCRIPTS = Path(settings.BASE_DIR).parent / "infra" / "backup"
pytestmark = [
    pytest.mark.backup,
    pytest.mark.django_db(transaction=True, serialized_rollback=True),
    pytest.mark.skipif(not shutil.which("age") or not shutil.which("pg_dump"), reason="нужны age и pg_dump"),
]


def _env(**extra):
    cfg = connection.settings_dict
    env = {**os.environ, "PGHOST": cfg["HOST"], "PGPORT": str(cfg["PORT"]), "PGUSER": cfg["USER"],
           "PGPASSWORD": cfg["PASSWORD"]}
    env.update(extra)
    return env


def _run(script, *args, **env):
    return subprocess.run([str(SCRIPTS / script), *args], env=_env(**env), capture_output=True, text=True, timeout=180)


def _dropdb(name):
    subprocess.run(["dropdb", "--if-exists", name], env=_env(), check=False, capture_output=True)


def _digest(dbname):
    """Содержимое всех таблиц (число строк + md5), состояние RLS, политики и триггеры."""
    cfg = connection.settings_dict
    out = {}
    with psycopg.connect(dbname=dbname, user=cfg["USER"], password=cfg["PASSWORD"], host=cfg["HOST"],
                         port=cfg["PORT"]) as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1").fetchall()]
        for t in tables:
            out[t] = conn.execute(
                "SELECT count(*), coalesce(md5(string_agg(md5(r::text), '' ORDER BY md5(r::text))), '-') "
                f'FROM "{t}" r').fetchone()
        out["__rls__"] = conn.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class c JOIN pg_namespace n "
            "ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY 1").fetchall()
        out["__policies__"] = conn.execute(
            "SELECT tablename, policyname, permissive, qual FROM pg_policies WHERE schemaname = 'public' "
            "ORDER BY 1, 2").fetchall()
        out["__triggers__"] = conn.execute(
            "SELECT event_object_table, trigger_name, event_manipulation FROM information_schema.triggers "
            "WHERE trigger_schema = 'public' ORDER BY 1, 2, 3").fetchall()
    return out


def _verify_restore(dbname, documents_root, anchor):
    """manage.py verify_restore в отдельном процессе, подключённом к восстановленной базе."""
    env = {**os.environ, "DB_NAME": dbname, "DOCUMENTS_ROOT": str(documents_root)}
    return subprocess.run([sys.executable, "manage.py", "verify_restore", "--anchor", str(anchor)],
                          cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, timeout=120)


def test_full_backup_encrypt_restore_cycle(tmp_path, settings):
    settings.DOCUMENTS_ROOT = str(tmp_path / "documents")
    company = make_company()
    ceo = make_user(company, "CEO")
    with rls.rls_context(company.pk, ceo.pk, "CEO"):
        files = [services.upload(ceo, name="накладная.pdf", content=PDF).file,
                 services.upload(ceo, name="чек.png", content=PNG, is_confidential=True).file]
        audit.record("test.backup_probe", object_type="probe")
    source_db = connection.settings_dict["NAME"]

    # Временная пара ключей: секретный ключ существует только в каталоге теста.
    key_file, wrong_key = tmp_path / "keys" / "backup.key", tmp_path / "keys" / "wrong.key"
    key_file.parent.mkdir()
    for path in (key_file, wrong_key):
        subprocess.run(["age-keygen", "-o", str(path)], check=True, capture_output=True)
    recipient = subprocess.run(["age-keygen", "-y", str(key_file)], check=True, capture_output=True,
                               text=True).stdout.strip()
    anchor = tmp_path / "anchor.json"
    call_command("audit_anchor", "export", "--out", str(anchor))

    # 1. Копия.
    backup_root = tmp_path / "backups"
    result = _run("backup.sh", PGDATABASE=source_db, BACKUP_DIR=str(backup_root), AGE_RECIPIENT=recipient,
                  DOCUMENTS_ROOT=settings.DOCUMENTS_ROOT, AUDIT_ANCHOR_FILE=str(anchor))
    assert result.returncode == 0, result.stdout + result.stderr
    backup_dir = Path(result.stdout.strip().splitlines()[-1].removeprefix("BACKUP_OK "))
    names = sorted(p.name for p in backup_dir.iterdir())
    assert names == ["SHA256SUMS", "audit-anchor.json.age", "db.pgc.age", "documents.tar.age", "manifest.json"]
    # В копии нет открытых данных: ни содержимого документов, ни дампа.
    for path in backup_dir.glob("*.age"):
        blob = path.read_bytes()
        assert blob.startswith(b"age-encryption.org/v1") and PDF not in blob and b"PGDMP" not in blob
    assert [p.name for p in backup_root.iterdir()] == [backup_dir.name]  # незавершённых копий не осталось

    # 2. Проверка целостности: без ключа, с ключом, с чужим ключом, после порчи.
    assert "VERIFY_OK" in _run("verify.sh", str(backup_dir)).stdout
    verified = _run("verify.sh", str(backup_dir), AGE_IDENTITY_FILE=str(key_file))
    assert verified.returncode == 0 and "с расшифровкой" in verified.stdout, verified.stderr
    assert _run("verify.sh", str(backup_dir), AGE_IDENTITY_FILE=str(wrong_key)).returncode != 0
    damaged = tmp_path / "damaged"
    shutil.copytree(backup_dir, damaged)
    target = damaged / "db.pgc.age"
    target.chmod(0o600)
    blob = bytearray(target.read_bytes())
    blob[len(blob) // 2] ^= 0xFF
    target.write_bytes(bytes(blob))
    broken = _run("verify.sh", str(damaged))
    assert broken.returncode != 0 and "VERIFY_FAILED" in broken.stderr

    # 3. Восстановление в новую базу и новый каталог.
    restored_db, restored_docs = f"{source_db}_r_{uuid.uuid4().hex[:8]}", tmp_path / "restored-documents"
    try:
        refused = _run("restore.sh", str(backup_dir), AGE_IDENTITY_FILE=str(wrong_key), TARGET_DB=restored_db)
        assert refused.returncode != 0  # чужим ключом копия не восстанавливается
        result = _run("restore.sh", str(backup_dir), AGE_IDENTITY_FILE=str(key_file), TARGET_DB=restored_db,
                      DOCUMENTS_RESTORE_ROOT=str(restored_docs))
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stdout.strip().splitlines()[-1] == f"RESTORE_OK {restored_db} files_checked=2"

        # 4. Сверка: данные, RLS, политики и триггеры совпадают; документы побайтно те же.
        source, restored = _digest(source_db), _digest(restored_db)
        assert source.keys() == restored.keys()
        assert {k: v for k, v in source.items() if v != restored[k]} == {}
        assert source["documents_stored_file"][0] == 2 and source["audit_event"][0] >= 3
        for stored, content in zip(files, (PDF, PNG), strict=True):
            assert (restored_docs / stored.storage_key).read_bytes() == content

        # 4a. Права доступа после восстановления: роль приложения существует без обхода RLS, её права на
        #     таблицы восстановлены, RLS действует (без контекста — ни строки; конфиденциальный файл — только CEO).
        cfg = connection.settings_dict
        with psycopg.connect(dbname=restored_db, user=cfg["USER"], password=cfg["PASSWORD"], host=cfg["HOST"],
                             port=cfg["PORT"]) as conn:
            app_role = settings.DB_APP_ROLE
            assert conn.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s",
                                [app_role]).fetchone() == (False, False)
            not_forced = conn.execute(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'company_id' AND NOT a.attisdropped "
                "WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT (c.relrowsecurity AND c.relforcerowsecurity)"
            ).fetchall()
            assert not_forced == []
            conn.execute(f'SET ROLE "{app_role}"')
            assert conn.execute("SELECT count(*) FROM documents_stored_file").fetchone()[0] == 0
            for role, visible in (("ACCOUNTANT", 1), ("CEO", 2)):
                conn.execute("SELECT set_config('app.company_id', %s, true), set_config('app.role', %s, true)",
                             [str(company.pk), role])
                assert conn.execute("SELECT count(*) FROM documents_stored_file").fetchone()[0] == visible, role
            for sql in ("DELETE FROM audit_event", "UPDATE audit_event SET action = 'x'"):
                with pytest.raises(psycopg.Error):
                    with conn.transaction():
                        conn.execute(sql)
            conn.rollback()

        # 5. Сверка восстановленной копии командой verify_restore (в отдельном процессе, на новой базе):
        #    sha256 каждого файла = запись в базе, цепочка аудита цела, журнал согласован с якорем из копии.
        restored_anchor = tmp_path / "restored-anchor.json"
        subprocess.run(["age", "-d", "-i", str(key_file), "-o", str(restored_anchor),
                        str(backup_dir / "audit-anchor.json.age")], check=True, capture_output=True)
        check = _verify_restore(restored_db, restored_docs, restored_anchor)
        assert check.returncode == 0, check.stdout + check.stderr
        lines = check.stdout.strip().splitlines()
        assert lines[0] == "documents: checked=2" and "audit anchor: ok" in check.stdout
        assert lines[-1].startswith("RESTORE_VERIFY_OK files=2 ") and lines[-1].endswith("anchor=ok")
        (tmp_path / "verify-restore.log").write_text(result.stdout + check.stdout, encoding="utf-8")
        if os.environ.get("BACKUP_CYCLE_LOG"):
            shutil.copy(tmp_path / "verify-restore.log", os.environ["BACKUP_CYCLE_LOG"])

        # Порча восстановленного файла, лишний файл и изменённая запись журнала обнаруживаются.
        victim = restored_docs / files[0].storage_key
        victim.chmod(0o600)
        victim.write_bytes(PDF[:-1] + b"X")
        (restored_docs / "stray.bin").write_bytes(b"x")
        bad = _verify_restore(restored_db, restored_docs, restored_anchor)
        assert bad.returncode != 0 and "RESTORE_VERIFY_FAILED" in bad.stderr
        assert "sha256 не совпадает" in bad.stderr and "stray.bin" in bad.stderr
        victim.write_bytes(PDF)
        (restored_docs / "stray.bin").unlink()
        with psycopg.connect(dbname=restored_db, user=cfg["USER"], password=cfg["PASSWORD"], host=cfg["HOST"],
                             port=cfg["PORT"], autocommit=True) as conn:
            conn.execute("ALTER TABLE audit_event DISABLE TRIGGER USER")
            conn.execute("DELETE FROM audit_event WHERE action = 'test.backup_probe'")
        cut = _verify_restore(restored_db, restored_docs, restored_anchor)
        assert cut.returncode != 0 and "якорь" in cut.stderr

        # Восстановление поверх существующей базы запрещено.
        again = _run("restore.sh", str(backup_dir), AGE_IDENTITY_FILE=str(key_file), TARGET_DB=restored_db)
        assert again.returncode != 0 and "уже существует" in again.stderr
    finally:
        _dropdb(restored_db)


def test_backup_requires_recipient(tmp_path):
    result = _run("backup.sh", PGDATABASE=connection.settings_dict["NAME"], BACKUP_DIR=str(tmp_path))
    assert result.returncode != 0 and "AGE_RECIPIENT" in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_failed_backup_leaves_no_partial_copy(tmp_path):
    key = tmp_path / "k.key"
    subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
    recipient = subprocess.run(["age-keygen", "-y", str(key)], check=True, capture_output=True,
                               text=True).stdout.strip()
    out = tmp_path / "backups"
    result = _run("backup.sh", PGDATABASE="no_such_database_fin", BACKUP_DIR=str(out), AGE_RECIPIENT=recipient)
    assert result.returncode != 0 and "BACKUP_OK" not in result.stdout
    assert list(out.iterdir()) == []
