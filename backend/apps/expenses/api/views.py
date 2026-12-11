from rest_framework.response import Response
from rest_framework.views import APIView

from apps.counterparties.api.common import ALL_ROLES, get_or_404, idempotency_key, method_roles
from apps.expenses import services
from apps.expenses.models import ExpenseCategory

from .serializers import CategorySerializer, CategoryUpdateSerializer, RuleSerializer, RulesReplaceSerializer


class CategoryListView(APIView):
    permission_classes = [method_roles({"GET": ALL_ROLES, "POST": ("CEO",)})]

    def get(self, request):
        qs = ExpenseCategory.objects.all()
        if request.user.role != "CEO":
            qs = qs.filter(is_active=True)
        return Response({"results": CategorySerializer(qs, many=True).data})

    def post(self, request):
        idempotency_key(request)
        ser = CategorySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(CategorySerializer(services.create_category(ser.validated_data)).data, status=201)


class CategoryDetailView(APIView):
    permission_classes = [method_roles({"PATCH": ("CEO",)})]

    def patch(self, request, pk):
        cat = get_or_404(ExpenseCategory.objects, pk)
        ser = CategoryUpdateSerializer(cat, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        return Response(CategorySerializer(services.update_category(cat, ser.validated_data)).data)


class RequiredDocumentsView(APIView):
    """Матрица обязательных документов категории: чтение — все роли, замена — CEO."""

    permission_classes = [method_roles({"GET": ALL_ROLES, "PUT": ("CEO",)})]

    def get(self, request, pk):
        cat = get_or_404(ExpenseCategory.objects, pk)
        return Response({"category_id": str(cat.pk), "rules": RuleSerializer(cat.document_rules.all(), many=True).data})

    def put(self, request, pk):
        cat = get_or_404(ExpenseCategory.objects, pk)
        ser = RulesReplaceSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.replace_rules(cat, [dict(r) for r in ser.validated_data["rules"]])
        return Response({"category_id": str(cat.pk), "rules": RuleSerializer(cat.document_rules.all(), many=True).data})
