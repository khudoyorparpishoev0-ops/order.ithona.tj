"""Бэкенды хранения файлов: локальная ФС (разработка) и S3-совместимое хранилище.

Ключ объекта формирует сервис (компания/префикс/идентификатор) — имя файла пользователя в путь не попадает.
Объекты не перезаписываются.
"""
import os
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class StorageError(Exception):
    pass


class LocalStorage:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise StorageError("недопустимый ключ объекта")
        return path

    def save(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise StorageError("объект уже существует") from exc
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())

    def open(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as exc:
            raise StorageError("объект не найден") from exc

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def iter_keys(self):
        """Все объекты хранилища: (ключ, время изменения в секундах эпохи)."""
        if not self.root.is_dir():
            return
        for path in self.root.rglob("*"):
            if path.is_file():
                yield path.relative_to(self.root).as_posix(), path.stat().st_mtime


class S3Storage:
    """S3-совместимое хранилище. Клиент (интерфейс boto3: put_object/get_object/delete_object/head_object)
    передаётся при развёртывании через configure_s3(); сам модуль от SDK не зависит."""

    def __init__(self, client, bucket: str):
        if not bucket:
            raise ImproperlyConfigured("Не задан DOCUMENTS_S3_BUCKET")
        self.client, self.bucket = client, bucket

    def save(self, key: str, data: bytes) -> None:
        if self.exists(key):
            raise StorageError("объект уже существует")
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ServerSideEncryption="AES256")

    def open(self, key: str) -> bytes:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as exc:  # noqa: BLE001 — типы ошибок зависят от SDK
            raise StorageError("объект не найден") from exc

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:  # noqa: BLE001
            return False

    def iter_keys(self):
        """Все объекты бакета: (ключ, время изменения в секундах эпохи). Интерфейс boto3 list_objects_v2."""
        token = None
        while True:
            kwargs = {"Bucket": self.bucket, **({"ContinuationToken": token} if token else {})}
            page = self.client.list_objects_v2(**kwargs)
            for item in page.get("Contents", []):
                yield item["Key"], item["LastModified"].timestamp()
            token = page.get("NextContinuationToken")
            if not token:
                return


_s3_client = None


def configure_s3(client) -> None:
    global _s3_client
    _s3_client = client


def get_storage():
    if settings.DOCUMENTS_STORAGE == "s3":
        if _s3_client is None:
            raise ImproperlyConfigured("S3-клиент не настроен: вызовите documents.storage.configure_s3(client)")
        return S3Storage(_s3_client, settings.DOCUMENTS_S3_BUCKET)
    return LocalStorage(settings.DOCUMENTS_ROOT)
