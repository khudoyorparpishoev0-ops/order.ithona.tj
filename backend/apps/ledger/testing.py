"""Помощники для тестов других модулей. Данные вымышленные."""
import datetime as dt
import hashlib
import json

from django.db import connection


def make_backup(root, name="fin-backup-test", *, created: dt.datetime | None = None, database=None,
                payload=b"encrypted-dump-placeholder"):
    """Создаёт в каталоге root копию формата fin-backup/1 (без настоящего дампа) и возвращает её имя."""
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "db.pgc.age").write_bytes(payload)
    created = created or dt.datetime.now(dt.UTC)
    manifest = {"format": "fin-backup/1", "created_at": created.strftime("%Y%m%dT%H%M%SZ"),
                "database": database or connection.settings_dict["NAME"],
                "files": [{"name": "db.pgc.age", "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest(),
                           "plain_sha256": "0" * 64}]}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return name
