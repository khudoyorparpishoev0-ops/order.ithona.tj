"""Обход URL-конфигурации: все маршруты /api/v1 с их view и поддерживаемыми методами."""

import uuid
from dataclasses import dataclass

from django.urls import URLPattern, URLResolver, get_resolver

HTTP_METHODS = ("get", "post", "put", "patch", "delete")
_SAMPLE = {"uuid": str(uuid.UUID(int=1)), "int": "1", "str": "x", "slug": "x", "path": "x"}


@dataclass(frozen=True)
class Route:
    name: str
    pattern: str  # как объявлено, например api/v1/auth/me
    path: str  # с подставленными образцами параметров
    view_class: type | None
    methods: tuple[str, ...]


def _walk(patterns, prefix=""):
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _walk(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern), p


def _fill(pattern: str) -> str:
    out, i = "", 0
    while i < len(pattern):
        if pattern[i] == "<":
            j = pattern.index(">", i)
            conv = pattern[i + 1 : j].split(":")[0] if ":" in pattern[i + 1 : j] else "str"
            out += _SAMPLE.get(conv, "x")
            i = j + 1
        else:
            out += pattern[i]
            i += 1
    return "/" + out


def api_routes() -> list[Route]:
    routes = []
    for pattern, p in _walk(get_resolver().url_patterns):
        if not pattern.startswith("api/v1/"):
            continue
        cls = getattr(p.callback, "view_class", None) or getattr(p.callback, "cls", None)
        actions = getattr(p.callback, "actions", None)  # ViewSet
        if actions:
            methods = tuple(m for m in HTTP_METHODS if m in actions)
        elif cls is not None:
            methods = tuple(m for m in HTTP_METHODS if hasattr(cls, m))
        else:
            methods = HTTP_METHODS
        routes.append(Route(p.name or pattern, pattern, _fill(pattern), cls, methods))
    return routes
