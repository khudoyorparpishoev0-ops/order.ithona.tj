"""JSON-рендерер API: Decimal никогда не превращается во float.

Штатный кодировщик DRF отдаёт «сырой» Decimal (ответ, собранный вручную, мимо сериализатора) как float —
это потеря точности для денег. Здесь любое Decimal уходит строкой, как и поля DecimalField.
"""
from decimal import Decimal

from rest_framework.renderers import JSONRenderer
from rest_framework.utils.encoders import JSONEncoder


class MoneySafeJSONEncoder(JSONEncoder):
    def default(self, obj):
        if isinstance(obj, Decimal):
            return format(obj, "f")
        return super().default(obj)


class MoneySafeJSONRenderer(JSONRenderer):
    encoder_class = MoneySafeJSONEncoder
