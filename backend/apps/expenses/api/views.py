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


# ---------- Административный бюджет и реестр активов (A3-05b) — только CEO ----------

from rest_framework import serializers as _s  # noqa: E402

from apps.core.context import current_company_id  # noqa: E402
from apps.counterparties.api.common import roles_or_404  # noqa: E402
from apps.expenses import selectors  # noqa: E402
from apps.expenses.models import AdminBudget  # noqa: E402
from apps.ledger.api.common import step_up  # noqa: E402

CEO_ONLY = [roles_or_404("CEO")]


def _m(v):
    return None if v is None else f"{v:.2f}"


class AdminLineIn(_s.Serializer):
    category_id = _s.UUIDField()
    month = _s.IntegerField(min_value=1, max_value=12)
    amount = _s.DecimalField(max_digits=20, decimal_places=2, min_value=0)


class AdminBudgetIn(_s.Serializer):
    year = _s.IntegerField(min_value=2026, max_value=2100)
    lines = AdminLineIn(many=True)


class AdminBudgetLinesIn(_s.Serializer):
    lines = AdminLineIn(many=True)


def admin_budget_out(b) -> dict:
    return {"id": str(b.pk), "year": b.year, "version": b.version, "status": b.status,
            "approved_by": str(b.approved_by_id) if b.approved_by_id else None, "approved_at": b.approved_at,
            "lines": [{"category_id": str(x.category_id), "month": x.month, "amount": _m(x.amount)}
                      for x in b.lines.order_by("category__sort_order", "month")],
            "total": _m(sum((x.amount for x in b.lines.all()), selectors.Decimal("0.00")))}


class AdminBudgetView(APIView):
    """GET /admin-budget?year= — план/факт по категориям и месяцам."""

    permission_classes = CEO_ONLY

    def get(self, request):
        ser = _s.IntegerField(min_value=2026, max_value=2100)
        year = ser.run_validation(request.query_params.get("year"))
        data = selectors.admin_plan_fact(current_company_id(), year)
        cats = [{**{k: v for k, v in c.items() if k != "months"}, "category_id": str(c["category_id"]),
                 "plan": _m(c["plan"]), "fact": _m(c["fact"]), "deviation": _m(c["deviation"]),
                 "months": [{"month": m["month"], "plan": _m(m["plan"]), "fact": _m(m["fact"])} for m in c["months"]]}
                for c in data["categories"]]
        return Response({"year": year, "budget_id": str(data["budget_id"]) if data["budget_id"] else None,
                         "version": data["version"], "categories": cats,
                         "fact_without_admin_category": _m(data["fact_without_admin_category"]),
                         "plan_total": _m(data["plan_total"]), "fact_total": _m(data["fact_total"]),
                         "deviation_total": _m(data["deviation_total"])})


class AdminBudgetVersionsView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request):
        qs = AdminBudget.objects.order_by("-year", "-version")
        if request.query_params.get("year"):
            qs = qs.filter(year=int(request.query_params["year"]))
        return Response({"results": [admin_budget_out(b) for b in qs[:100]]})

    def post(self, request):
        step_up(request, self)  # ⚑ API_SPECIFICATION §18
        key = idempotency_key(request)
        ser = AdminBudgetIn(data=request.data)
        ser.is_valid(raise_exception=True)
        budget, created = services.create_admin_budget(ser.validated_data["year"],
                                                       [dict(x) for x in ser.validated_data["lines"]], key)
        return Response(admin_budget_out(budget), status=201 if created else 200)


class AdminBudgetVersionDetailView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request, pk):
        return Response(admin_budget_out(get_or_404(AdminBudget.objects, pk)))

    def put(self, request, pk):
        get_or_404(AdminBudget.objects, pk)
        ser = AdminBudgetLinesIn(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(admin_budget_out(services.update_admin_budget(pk, [dict(x) for x in
                                                                           ser.validated_data["lines"]])))


class AdminBudgetApproveView(APIView):
    permission_classes = CEO_ONLY

    def post(self, request, pk):
        step_up(request, self)  # ⚑ API_SPECIFICATION §18
        idempotency_key(request)
        get_or_404(AdminBudget.objects, pk)
        return Response(admin_budget_out(services.approve_admin_budget(pk)))


class FixedAssetsView(APIView):
    """GET /fixed-assets — реестр активов 1500 по главной книге (только чтение; актив возникает
    признанием по проверенному документу заявки категории «Долгосрочные активы»)."""

    permission_classes = CEO_ONLY

    def get(self, request):
        rows = selectors.fixed_assets(current_company_id())
        out = [{"payment_request_id": str(r["payment_request_id"]) if r["payment_request_id"] else None,
                "expense_category_id": str(r["expense_category_id"]) if r["expense_category_id"] else None,
                "category_name": r["category_name"],
                "project_id": str(r["project_id"]) if r["project_id"] else None,
                "first_date": r["first_date"], "cost": _m(r["cost"]),
                "entries": [{**e, "entry_id": str(e["entry_id"]), "amount_base": _m(e["amount_base"])}
                            for e in r["entries"]]} for r in rows]
        return Response({"results": out, "total_cost": _m(sum((r["cost"] for r in rows), selectors.Decimal("0")))})
