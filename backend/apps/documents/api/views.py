"""API файлов. Все роли с полноценной сессией; доступ к конкретному файлу — по правам объекта-владельца."""
from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponse
from rest_framework import serializers
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api_errors import DomainError
from apps.core.api_helpers import ALL_ROLES, get_or_404, roles_or_404
from apps.documents import access, services
from apps.documents.models import Document, StoredFile

AnyRole = roles_or_404(*ALL_ROLES)


class FileSerializer(serializers.ModelSerializer):
    class Meta:
        model = StoredFile
        fields = ["id", "original_name", "mime", "size", "sha256", "av_status", "owner_type", "owner_id",
                  "document", "is_confidential", "is_locked", "uploaded_by", "created_at"]


class UploadSerializer(serializers.Serializer):
    file = serializers.FileField(allow_empty_file=True)
    owner_type = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    owner_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    document_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    is_confidential = serializers.BooleanField(required=False, default=False)


def _serve(stored: StoredFile, data: bytes) -> HttpResponse:
    response = HttpResponse(data, content_type=stored.mime)
    # Всегда вложением: браузер не исполняет и не встраивает содержимое.
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(stored.original_name)}"
    response["Content-Length"] = str(len(data))
    return response


class FileListView(APIView):
    permission_classes = [AnyRole]
    parser_classes = [MultiPartParser, JSONParser]

    def get(self, request):
        owner_type, owner_id = request.query_params.get("owner_type"), request.query_params.get("owner_id")
        if not owner_type or not owner_id:
            raise DomainError("validation_error", "Нужны параметры owner_type и owner_id", status=422)
        try:
            owner_id = serializers.UUIDField().to_internal_value(owner_id)
        except serializers.ValidationError as exc:
            raise DomainError("validation_error", "owner_id должен быть UUID", status=422) from exc
        rows = services.files_of(request.user, owner_type, owner_id)
        return Response({"results": FileSerializer(rows, many=True).data})

    def post(self, request):
        data = UploadSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        upload = v["file"]
        if upload.size > settings.DOCUMENTS_MAX_BYTES:
            raise DomainError("file_too_large", "Файл больше допустимого размера", status=413,
                              details={"max_bytes": settings.DOCUMENTS_MAX_BYTES})
        document = None
        if v["document_id"]:
            document = get_or_404(Document.objects.prefetch_related("allocations"), v["document_id"])
            if not access.can_view_document(request.user, document):
                raise DomainError("not_found", "Не найдено", status=404)
        result = services.upload(
            request.user, name=upload.name, content=upload.read(), owner_type=v["owner_type"],
            owner_id=v["owner_id"], document=document, is_confidential=v["is_confidential"],
        )
        body = FileSerializer(result.file).data
        body["duplicates"] = [{"id": str(f.pk), "original_name": f.original_name} for f in result.duplicates]
        return Response(body, status=201)


class FileDetailView(APIView):
    permission_classes = [AnyRole]

    def get(self, request, file_id):
        return Response(FileSerializer(services.get_file(request.user, file_id)).data)

    def delete(self, request, file_id):
        services.delete_file(request.user, services.get_file(request.user, file_id))
        return Response(status=204)


class FileContentView(APIView):
    permission_classes = [AnyRole]

    def get(self, request, file_id):
        stored = services.get_file(request.user, file_id)
        return _serve(stored, services.read(request.user, stored))


class FileLinkView(APIView):
    permission_classes = [AnyRole]

    def post(self, request, file_id):
        token = services.issue_link(request.user, services.get_file(request.user, file_id))
        return Response({"token": token, "url": f"/api/v1/documents/download/{token}",
                         "expires_in": settings.DOCUMENTS_LINK_TTL_SECONDS}, status=201)


class DownloadView(APIView):
    """Одноразовая ссылка: нужна действующая сессия того же пользователя; второй раз не работает."""

    permission_classes = [AnyRole]

    def get(self, request, token):
        stored, data = services.redeem_link(request.user, token)
        return _serve(stored, data)
