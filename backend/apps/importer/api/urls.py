from django.urls import path

from . import views as v

urlpatterns = [
    path("import-batches", v.BatchesView.as_view(), name="import-batches"),
    path("import-batches/<uuid:pk>", v.BatchView.as_view(), name="import-batch"),
    path("import-batches/<uuid:pk>/attachments", v.BatchAttachmentView.as_view(), name="import-batch-attachments"),
    path("import-batches/<uuid:pk>/confirm", v.BatchConfirmView.as_view(), name="import-batch-confirm"),
    path("import-batches/<uuid:pk>/cancel", v.BatchCancelView.as_view(), name="import-batch-cancel"),
]
