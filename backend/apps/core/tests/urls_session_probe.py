from django.db import connection
from django.urls import path
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class SessionProbe(APIView):
    permission_classes = [AllowAny]
    authentication_classes: list = []

    def get(self, request):
        with connection.cursor() as cur:
            cur.execute("SELECT session_user, current_setting('is_superuser')")
            user, is_super = cur.fetchone()
        return Response({"session_user": user, "is_superuser": is_super})


urlpatterns = [path("session-probe", SessionProbe.as_view())]
