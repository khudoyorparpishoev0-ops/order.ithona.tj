from rest_framework import serializers

from apps.core.models import Currency
from apps.counterparties.models import Customer
from apps.expenses.models import BudgetItem
from apps.projects import services
from apps.projects.models import (
    Budget,
    BudgetOverrunApproval,
    Contract,
    ContractAmendment,
    ContractStage,
    DueCondition,
    Project,
    StageType,
)

MONEY = {"max_digits": 20, "decimal_places": 2}


class ProjectSerializer(serializers.ModelSerializer):
    customer = serializers.PrimaryKeyRelatedField(source="customer_id", read_only=True)

    class Meta:
        model = Project
        fields = ["id", "code", "name", "customer", "status", "status_reason", "description", "created_at"]


class ProjectWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    customer = serializers.UUIDField(required=False, allow_null=True)
    description = serializers.CharField(required=False, allow_blank=True)

    def validate_customer(self, value):
        if value is not None and not Customer.objects.filter(pk=value).exists():
            raise serializers.ValidationError("Заказчик не найден")
        return value


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=512)


class StageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContractStage
        fields = ["id", "position", "name", "stage_type", "amount", "due_condition", "due_days", "due_date"]


class StageWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    stage_type = serializers.ChoiceField(choices=StageType.choices)
    amount = serializers.DecimalField(**MONEY)
    due_condition = serializers.ChoiceField(choices=DueCondition.choices)
    due_days = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    due_date = serializers.DateField(required=False, allow_null=True)


class AmendmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContractAmendment
        fields = ["id", "number", "signed_on", "new_amount", "description", "created_at"]


class AmendmentWriteSerializer(serializers.Serializer):
    number = serializers.CharField(max_length=64)
    signed_on = serializers.DateField(required=False, allow_null=True)
    new_amount = serializers.DecimalField(**MONEY)
    description = serializers.CharField(required=False, allow_blank=True)


class ContractSerializer(serializers.ModelSerializer):
    project = serializers.PrimaryKeyRelatedField(source="project_id", read_only=True)
    currency = serializers.CharField(source="currency_id", read_only=True)
    effective_amount = serializers.SerializerMethodField()
    stages = StageSerializer(many=True, read_only=True)
    amendments = AmendmentSerializer(many=True, read_only=True)

    class Meta:
        model = Contract
        fields = ["id", "project", "number", "signed_on", "amount", "effective_amount", "currency", "payment_terms",
                  "stages", "amendments", "created_at"]

    def get_effective_amount(self, obj):
        return str(services.effective_contract_amount(obj))


class ContractWriteSerializer(serializers.Serializer):
    number = serializers.CharField(max_length=64)
    signed_on = serializers.DateField(required=False, allow_null=True)
    amount = serializers.DecimalField(**MONEY)
    currency = serializers.CharField(max_length=3, required=False)
    payment_terms = serializers.CharField(required=False, allow_blank=True)

    def validate_currency(self, value):
        if not Currency.objects.filter(pk=value, is_active=True).exists():
            raise serializers.ValidationError("Валюта не найдена или не активна")
        return value

    def validate(self, attrs):
        if "currency" in attrs:
            attrs["currency_id"] = attrs.pop("currency")
        return attrs


class LineSerializer(serializers.Serializer):
    budget_item = serializers.ChoiceField(choices=BudgetItem.choices)
    amount = serializers.DecimalField(**MONEY, min_value=0)


class BudgetSerializer(serializers.ModelSerializer):
    project = serializers.PrimaryKeyRelatedField(source="project_id", read_only=True)
    lines = LineSerializer(many=True, read_only=True)
    total = serializers.SerializerMethodField()

    class Meta:
        model = Budget
        fields = ["id", "project", "version", "status", "warn_threshold_pct", "lines", "total", "approved_at",
                  "created_at"]

    def get_total(self, obj):
        return str(sum((line.amount for line in obj.lines.all()), services.ZERO))


class BudgetWriteSerializer(serializers.Serializer):
    lines = LineSerializer(many=True, required=False)
    warn_threshold_pct = serializers.IntegerField(required=False, min_value=1, max_value=100)


class OverrunSerializer(serializers.ModelSerializer):
    class Meta:
        model = BudgetOverrunApproval
        fields = ["id", "budget_item", "payment_request_id", "amount", "reason", "created_at"]


class OverrunWriteSerializer(serializers.Serializer):
    budget_item = serializers.ChoiceField(choices=BudgetItem.choices)
    amount = serializers.DecimalField(**MONEY)
    reason = serializers.CharField(allow_blank=True)
    payment_request_id = serializers.UUIDField(required=False, allow_null=True)
