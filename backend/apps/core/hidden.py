from rest_framework.exceptions import NotFound


class HiddenFromRole(NotFound):
    """Ресурс закрыт для роли: клиенту — обычный 404, в аудит — запись об отказе в доступе."""
