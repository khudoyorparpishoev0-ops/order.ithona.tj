import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
application = get_asgi_application()

from django.conf import settings  # noqa: E402
from django.core.exceptions import ImproperlyConfigured  # noqa: E402

# Сервер приложения не запускается в режиме отладки, если это не разрешено явно (только разработка).
if settings.DEBUG and os.environ.get("ALLOW_DEBUG_SERVER") != "1":
    raise ImproperlyConfigured("DJANGO_DEBUG=1 запрещён для сервера приложения без ALLOW_DEBUG_SERVER=1")
