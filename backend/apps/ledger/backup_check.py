"""Проверка резервной копии перед необратимой по смыслу операцией (замена источника остатков, решение №4).

Ссылка на копию не принимается на слово: каталог копии должен существовать в настроенном хранилище (BACKUP_DIR),
манифест формата fin-backup/1 (infra/backup/backup.sh) — относиться к этой базе, быть свежим, а размер и
sha256 каждого файла — совпадать с манифестом. Расшифровка и пробное восстановление — infra/backup/verify.sh
с ключом (выполняет оператор; здесь ключа нет и быть не должно).
"""
import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path

from django.conf import settings
from django.db import connection

from .exceptions import BackupNotVerified

FORMAT = "fin-backup/1"
MAX_AGE_HOURS = 24
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def backup_root() -> Path | None:
    root = getattr(settings, "BACKUP_DIR", None) or os.environ.get("BACKUP_DIR")
    return Path(root) if root else None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_backup(reference: str, *, max_age_hours: int = MAX_AGE_HOURS, now: dt.datetime | None = None) -> dict:
    """Возвращает {"reference", "created_at", "manifest_sha256", "files"} или бросает BackupNotVerified."""
    root = backup_root()
    if root is None:
        raise BackupNotVerified("Хранилище резервных копий не настроено (BACKUP_DIR)")
    if not reference or not _NAME.match(reference) or ".." in reference:
        raise BackupNotVerified("Недопустимая ссылка на резервную копию")
    folder = root / reference
    manifest_path = folder / "manifest.json"
    if not folder.is_dir() or not manifest_path.is_file():
        raise BackupNotVerified("Резервная копия не найдена")
    try:
        manifest = json.loads(manifest_path.read_text())
        created = dt.datetime.strptime(manifest["created_at"], "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.UTC)
        files = manifest["files"]
    except (ValueError, KeyError, TypeError) as exc:
        raise BackupNotVerified("Манифест резервной копии повреждён") from exc
    if manifest.get("format") != FORMAT:
        raise BackupNotVerified("Неизвестный формат манифеста резервной копии")
    if manifest.get("database") != connection.settings_dict["NAME"]:
        raise BackupNotVerified("Резервная копия относится к другой базе данных")
    now = now or dt.datetime.now(dt.UTC)
    if created > now + dt.timedelta(minutes=5) or now - created > dt.timedelta(hours=max_age_hours):
        raise BackupNotVerified(f"Резервная копия не свежая: нужна копия не старше {max_age_hours} ч")
    names = {f.get("name") for f in files}
    if "db.pgc.age" not in names:
        raise BackupNotVerified("В резервной копии нет дампа базы данных")
    for f in files:
        path = folder / str(f.get("name", ""))
        if not _NAME.match(str(f.get("name", ""))) or not path.is_file():
            raise BackupNotVerified("В резервной копии не хватает файла из манифеста")
        if path.stat().st_size != f.get("size") or _sha256(path) != f.get("sha256"):
            raise BackupNotVerified("Контрольная сумма файла резервной копии не совпала")
    return {"reference": reference, "created_at": created.isoformat(), "manifest_sha256": _sha256(manifest_path),
            "files": sorted(names)}
