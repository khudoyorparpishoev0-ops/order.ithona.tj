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


urlpatterns = discover_api_urls()

if settings.DEBUG:
    from drf_spectacular.views import SpectacularAPIView

    urlpatterns.append(path("api/schema/", SpectacularAPIView.as_view(permission_classes=[]), name="schema"))
