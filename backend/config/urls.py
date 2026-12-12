from django.conf import settings
from django.urls import include, path


def discover_api_urls():
    """Маршруты модулей подключаются автоматически: apps/<module>/api/urls.py под /api/v1/."""
    apps_dir = settings.BASE_DIR / "apps"
    return [
        path("api/v1/", include(f"apps.{p.name}.api.urls"))
        for p in sorted(apps_dir.iterdir())
        if (p / "api" / "urls.py").exists()
    ]


def healthz(_request):
    """Проверка живости для контейнера и nginx: только «БД отвечает», без данных и без версии."""
    from django.db import connection
    from django.http import JsonResponse

    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
    except Exception:  # noqa: BLE001 — любая ошибка соединения означает «не готов»
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


urlpatterns = [path("healthz", healthz, name="healthz"), *discover_api_urls()]

if settings.DEBUG:
    from drf_spectacular.views import SpectacularAPIView

    urlpatterns.append(path("api/schema/", SpectacularAPIView.as_view(permission_classes=[]), name="schema"))
