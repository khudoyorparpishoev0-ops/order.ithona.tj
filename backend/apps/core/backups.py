"""Состояние резервных копий: читает манифесты, которые пишет infra/backup/backup.sh.

Только чтение. Копии не создаёт и не расшифровывает; проверка (verify) сверяет размер и SHA-256
зашифрованных файлов с манифестом и файлом SHA256SUMS. Пробное восстановление — infra/backup/verify.sh.
"""
import datetime as dt
import hashlib
import json
from pathlib import Path

from django.conf import settings
from django.utils import timezone

PREFIX = "fin-backup-"
FORMAT = "fin-backup/1"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _created_at(raw: str):
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return dt.datetime.strptime(raw, fmt).replace(tzinfo=dt.UTC)
        except (ValueError, TypeError):
            continue
    try:
        parsed = dt.datetime.fromisoformat(raw)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)
    except (ValueError, TypeError):
        return None


def check_copy(folder: Path) -> tuple[dict | None, list[str]]:
    """Возвращает (манифест, список проблем). Пустой список проблем — файлы копии совпадают с манифестом."""
    problems: list[str] = []
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, ["manifest_unreadable"]
    if manifest.get("format") != FORMAT:
        problems.append("unknown_format")
    files = manifest.get("files") or []
    if not any(f.get("name") == "db.pgc.age" for f in files):
        problems.append("database_dump_missing")
    for item in files:
        name = str(item.get("name", ""))
        path = folder / name
        if "/" in name or not name.endswith(".age") or not path.is_file():
            problems.append(f"file_missing:{name}")
            continue
        if path.stat().st_size != item.get("size"):
            problems.append(f"size_mismatch:{name}")
        elif _sha256(path) != item.get("sha256"):
            problems.append(f"sha256_mismatch:{name}")
    sums = folder / "SHA256SUMS"
    if not sums.is_file():
        problems.append("sha256sums_missing")
    else:
        listed = dict(reversed(line.split(None, 1)) for line in sums.read_text().splitlines() if line.strip())
        expected = listed.get("manifest.json") or listed.get("*manifest.json")
        if expected != _sha256(folder / "manifest.json"):
            problems.append("manifest_sha256_mismatch")
    return manifest, problems


def status(verify: bool = False) -> dict:
    root = settings.BACKUP_DIR
    if not root:
        return {"configured": False, "count": 0, "latest": None}
    base = Path(root)
    if not base.is_dir():
        return {"configured": True, "count": 0, "latest": None, "problem": "backup_dir_unavailable"}
    copies = sorted(p for p in base.iterdir() if p.is_dir() and p.name.startswith(PREFIX))
    if not copies:
        return {"configured": True, "count": 0, "latest": None}
    folder = copies[-1]
    if verify:
        manifest, problems = check_copy(folder)
    else:
        try:
            manifest, problems = json.loads((folder / "manifest.json").read_text(encoding="utf-8")), None
        except (OSError, ValueError):
            manifest, problems = None, ["manifest_unreadable"]
    manifest = manifest or {}
    created = _created_at(manifest.get("created_at"))
    age_hours = None
    if created:
        age_hours = int((timezone.now() - created).total_seconds() // 3600)
    return {
        "configured": True,
        "count": len(copies),
        "latest": {
            "name": folder.name,
            "created_at": created.isoformat() if created else None,
            "age_hours": age_hours,
            "database": manifest.get("database"),
            "documents_count": manifest.get("documents_count"),
            "files": [{"name": f.get("name"), "size": f.get("size")} for f in manifest.get("files") or []],
            "verified": None if problems is None else not problems,
            "problems": problems or [],
        },
    }
