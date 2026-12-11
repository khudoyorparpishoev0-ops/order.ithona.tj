"""Деньги в API — только строки: DRF не должен превращать Decimal во float ни в одном модуле."""
import importlib
import inspect
import json
import pkgutil
from decimal import Decimal

import pytest
from django.conf import settings
from rest_framework import serializers
from rest_framework.settings import api_settings

import apps


def _serializer_classes():
    for mod in pkgutil.walk_packages(apps.__path__, "apps."):
        if ".tests" in mod.name or ".migrations" in mod.name or ".api." not in mod.name:
            continue
        module = importlib.import_module(mod.name)
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if issubclass(obj, serializers.Serializer) and obj.__module__ == module.__name__:
                yield obj


def test_decimal_is_coerced_to_string_globally():
    assert settings.REST_FRAMEWORK["COERCE_DECIMAL_TO_STRING"] is True
    field = serializers.DecimalField(max_digits=20, decimal_places=2)
    assert field.to_representation(Decimal("1500.50")) == "1500.50"


def test_no_serializer_uses_float_or_disables_string_coercion():
    offenders = []
    for cls in _serializer_classes():
        try:
            fields = cls().fields
        except Exception as exc:  # noqa: BLE001 — сериализатор, требующий аргументов, проверяется по объявленным полям
            fields = getattr(cls, "_declared_fields", {})
            assert fields is not None, exc
        for name, field in fields.items():
            if isinstance(field, serializers.FloatField):
                offenders.append(f"{cls.__module__}.{cls.__name__}.{name}: FloatField")
            if isinstance(field, serializers.DecimalField) and getattr(field, "coerce_to_string", True) is False:
                offenders.append(f"{cls.__module__}.{cls.__name__}.{name}: coerce_to_string=False")
    assert not offenders, offenders


def test_raw_decimal_in_response_is_not_rendered_as_json_number_silently():
    """Ответ, собранный вручную (Response({"amount": Decimal})), DRF отдаёт строкой, а не числом с плавающей точкой."""
    renderer = api_settings.DEFAULT_RENDERER_CLASSES[0]()
    payload = {"amount": Decimal("0.10"), "big": Decimal("12345678901234567.89"), "nested": [Decimal("1E+2")]}
    raw = renderer.render(payload)
    body = json.loads(raw)
    assert body == {"amount": "0.10", "big": "12345678901234567.89", "nested": ["100"]}


@pytest.mark.django_db
def test_settings_endpoint_returns_money_as_strings(api_client_for):
    data = api_client_for("CEO").get("/api/v1/settings/company").json()
    assert data["accountant_self_close_limit"] == "0.00"
