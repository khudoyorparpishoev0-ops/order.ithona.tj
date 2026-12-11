from rest_framework import serializers

from apps.counterparties.models import Customer, Supplier

_COMMON = ["id", "name", "short_name", "tax_id", "contact_person", "phone", "email", "address", "notes", "is_active",
           "created_at"]


class SupplierSerializer(serializers.ModelSerializer):
    default_currency = serializers.CharField(source="default_currency_id", required=False)

    class Meta:
        model = Supplier
        fields = [*_COMMON, "default_currency", "payment_terms_days"]
        read_only_fields = ["id", "created_at"]

    def validate_default_currency(self, value):
        from apps.core.models import Currency

        if not Currency.objects.filter(pk=value, is_active=True).exists():
            raise serializers.ValidationError("Неизвестная или неактивная валюта")
        return value


class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = _COMMON
        read_only_fields = ["id", "created_at"]
