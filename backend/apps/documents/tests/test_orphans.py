import datetime as dt
import os
import time

import pytest
from django.core.management import CommandError, call_command
from django.db import connection

from apps.core import rls
from apps.documents import services, storage
from apps.documents.management.commands.cleanup_orphan_files import find_orphans
from apps.documents.models import StoredFile

from .conftest import PDF

pytestmark = pytest.mark.django_db


def _age(key, hours):
    path = storage.get_storage()._path(key)
    old = time.time() - hours * 3600
    os.utime(path, (old, old))


@pytest.mark.db_owner("команда обслуживания выполняется владельцем")
def test_only_old_objects_without_record_are_removed(company, users, other_company, capsys):
    with rls.rls_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"):
        live = services.upload(users["ACCOUNTANT"], name="n.pdf", content=PDF).file
    store = storage.get_storage()
    store.save(f"{company.pk}/aa/orphan-old", b"x")
    store.save(f"{other_company.pk}/bb/orphan-fresh", b"y")
    _age(live.storage_key, 100)
    _age(f"{company.pk}/aa/orphan-old", 100)
    assert find_orphans("default", 24 * 3600) == [f"{company.pk}/aa/orphan-old"]

    call_command("cleanup_orphan_files")  # без --delete — только отчёт
    assert store.exists(f"{company.pk}/aa/orphan-old") and "ORPHANS_FOUND=1" in capsys.readouterr().out
    call_command("cleanup_orphan_files", "--delete")
    assert "ORPHANS_DELETED=1" in capsys.readouterr().out
    assert not store.exists(f"{company.pk}/aa/orphan-old")
    assert store.exists(f"{other_company.pk}/bb/orphan-fresh")          # свежий объект не трогаем
    assert store.exists(live.storage_key) and StoredFile.unscoped.filter(pk=live.pk).exists()


@pytest.mark.db_owner("команда обслуживания выполняется владельцем")
def test_refuses_to_run_under_role_subject_to_rls(company, users, settings):
    with rls.rls_context(company.pk, users["ACCOUNTANT"].pk, "ACCOUNTANT"):
        live = services.upload(users["ACCOUNTANT"], name="n.pdf", content=PDF).file
        _age(live.storage_key, 100)
    with rls.rls_context(None, None, None):  # роль приложения, записи скрыты RLS
        with pytest.raises(CommandError, match="RLS"):
            call_command("cleanup_orphan_files", "--delete")
    assert storage.get_storage().exists(live.storage_key)
    with pytest.raises(CommandError, match="min-age"):
        call_command("cleanup_orphan_files", "--min-age-hours", "0")


def test_s3_iter_keys_follows_pagination():
    class Fake:
        def list_objects_v2(self, Bucket, ContinuationToken=None):  # noqa: N803
            stamp = dt.datetime(2027, 1, 1, tzinfo=dt.UTC)
            if ContinuationToken is None:
                return {"Contents": [{"Key": "a", "LastModified": stamp}], "NextContinuationToken": "t"}
            return {"Contents": [{"Key": "b", "LastModified": stamp}]}

    assert [k for k, _ in storage.S3Storage(Fake(), "bucket").iter_keys()] == ["a", "b"]
    assert connection is not None
