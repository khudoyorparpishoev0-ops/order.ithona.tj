"""API уведомлений: каждый пользователь — только свои. Чужое уведомление = несуществующее (404)."""
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api_errors import DomainError
from apps.identity.permissions import FullSession
from apps.notifications import selectors, services

from .serializers import notification_out

MAX_PAGE = 200


class Base(APIView):
    permission_classes = [FullSession]


class NotificationsView(Base):
    def get(self, request):
        qs = selectors.my_notifications()
        if request.query_params.get("unread") == "true":
            qs = qs.filter(read_at__isnull=True)
        try:
            limit = min(max(int(request.query_params.get("limit", 50)), 1), MAX_PAGE)
            offset = max(int(request.query_params.get("offset", 0)), 0)
        except ValueError as exc:
            raise DomainError("validation_error", "Неверные параметры страницы", status=400) from exc
        return Response({"results": [notification_out(n) for n in qs[offset:offset + limit]],
                         "limit": limit, "offset": offset})


class UnreadCountView(Base):
    def get(self, request):
        return Response({"unread": selectors.unread_count()})


class ReadView(Base):
    def post(self, request, pk):
        return Response(notification_out(services.mark_read(pk)))


class ReadAllView(Base):
    def post(self, request):
        return Response({"marked": services.mark_all_read()})
