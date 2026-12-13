"""Учения PITR: вымышленные файлы документов в локальном хранилище + записи documents_stored_file.

Запуск (из backend/, вызывает infra/backup/pitr_drill.sh в режиме PITR_CLEAN_SERVER=1):
    DOCUMENTS_ROOT=/var/tmp/fin_pitr/documents PITR_DOCS=20 python manage.py shell -c "exec(open('../infra/backup/pitr_seed_docs.py').read())"
Содержимое файлов — синтетический текст; реальных документов нет. sha256 и размер пишутся в базу,
после восстановления verify_restore сверяет с ними файлы из зашифрованного архива.
"""
import hashlib
import os

from apps.core.rls import rls_context
from apps.documents.models import AvStatus, StoredFile
from apps.documents.storage import LocalStorage
from apps.identity.models import Role
from django.conf import settings
from django.db import connection

NAME = "ООО «Учения PITR»"
count = int(os.environ.get("PITR_DOCS", "20"))
storage = LocalStorage(settings.DOCUMENTS_ROOT)
with connection.cursor() as cur:
    cur.execute("SELECT id FROM core_company WHERE name = %s", [NAME])
    company_id = cur.fetchone()[0]
    cur.execute("SELECT id FROM identity_user WHERE company_id = %s AND role = %s", [company_id, Role.CEO])
    ceo_id = cur.fetchone()[0]
for i in range(count):
    data = (f"PITR synthetic document {i}\n" * (50 + i)).encode()
    key = f"pitr/{company_id}/doc-{i:03d}.txt"
    storage.save(key, data)
    with rls_context(company_id, ceo_id, Role.CEO):
        StoredFile.objects.create(company_id=company_id, original_name=f"doc-{i:03d}.txt", storage_key=key,
                                  sha256=hashlib.sha256(data).hexdigest(), size=len(data), mime="text/plain",
                                  av_status=AvStatus.SKIPPED, uploaded_by_id=ceo_id)
print(f"PITR_DOCS_OK count={count}")
