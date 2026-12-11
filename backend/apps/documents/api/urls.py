from django.urls import path

from . import views

urlpatterns = [
    path("documents/files", views.FileListView.as_view()),
    path("documents/files/<uuid:file_id>", views.FileDetailView.as_view()),
    path("documents/files/<uuid:file_id>/content", views.FileContentView.as_view()),
    path("documents/files/<uuid:file_id>/link", views.FileLinkView.as_view()),
    path("documents/download/<str:token>", views.DownloadView.as_view()),
]
