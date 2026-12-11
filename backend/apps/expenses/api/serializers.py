from rest_framework import serializers

from apps.expenses.models import ExpenseCategory, RequiredDocumentRule


class RuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = RequiredDocumentRule
        fields = ["doc_type", "requirement", "payment_form", "min_amount", "max_amount"]


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ExpenseCategory
        fields = ["id", "code", "name", "kind", "budget_item", "is_capital_asset", "is_active", "sort_order"]
        read_only_fields = ["id"]


class CategoryUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExpenseCategory
        fields = ["name", "is_active", "sort_order"]


class RulesReplaceSerializer(serializers.Serializer):
    rules = RuleSerializer(many=True)
