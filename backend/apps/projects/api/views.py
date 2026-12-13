"""API проектов. Всё, кроме краткого списка, существует только для CEO (остальным — 404)."""
from decimal import Decimal

from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.idempotency import idempotent
from apps.counterparties.api.common import ALL_ROLES, get_or_404, idempotency_key, roles_or_404
from apps.expenses.models import BudgetItem
from apps.projects import selectors, services
from apps.projects.models import Budget, BudgetOverrunApproval, Contract, Project

from . import serializers as s

CEO_ONLY = [roles_or_404("CEO")]


def _valid(serializer_cls, request, **kwargs):
    ser = serializer_cls(data=request.data, **kwargs)
    ser.is_valid(raise_exception=True)
    return ser.validated_data


def _created(serializer_cls, pair):
    obj, created = pair
    return Response(serializer_cls(obj).data, status=201 if created else 200)


class ProjectLookupView(APIView):
    """Выбор проекта при создании заявки: только id и название."""

    permission_classes = [roles_or_404(*ALL_ROLES)]

    def get(self, request):
        return Response({"results": list(selectors.project_lookup())})


class ProjectListView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request):
        qs = Project.objects.order_by("-created_at")
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return Response({"results": s.ProjectSerializer(qs, many=True).data})

    def post(self, request):
        key = idempotency_key(request)
        data = _valid(s.ProjectWriteSerializer, request)
        return _created(s.ProjectSerializer, services.create_project(
            name=data["name"], customer_id=data.get("customer"), description=data.get("description", ""),
            idempotency_key=key))


class ProjectDetailView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request, pk):
        return Response(s.ProjectSerializer(get_or_404(Project.objects, pk)).data)

    def patch(self, request, pk):
        project = get_or_404(Project.objects, pk)
        data = _valid(s.ProjectWriteSerializer, request, partial=True)
        if "customer" in data:
            data["customer_id"] = data.pop("customer")
        return Response(s.ProjectSerializer(services.update_project(project, data)).data)


class ProjectCommandView(APIView):
    permission_classes = CEO_ONLY
    command = None

    @idempotent
    def post(self, request, pk):
        get_or_404(Project.objects, pk)
        data = _valid(s.ReasonSerializer, request)
        project = services.change_status(pk, self.command, data.get("reason", ""))
        return Response(s.ProjectSerializer(project).data)


class ProjectContractsView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request, pk):
        project = get_or_404(Project.objects, pk)
        return Response({"results": s.ContractSerializer(project.contracts.order_by("created_at"), many=True).data})

    def post(self, request, pk):
        key = idempotency_key(request)
        project = get_or_404(Project.objects, pk)
        return _created(s.ContractSerializer,
                        services.create_contract(project, _valid(s.ContractWriteSerializer, request), key))


class ContractDetailView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request, pk):
        return Response(s.ContractSerializer(get_or_404(Contract.objects, pk)).data)

    def patch(self, request, pk):
        contract = get_or_404(Contract.objects, pk)
        data = _valid(s.ContractWriteSerializer, request, partial=True)
        return Response(s.ContractSerializer(services.update_contract(contract, data)).data)


class ContractAmendmentsView(APIView):
    permission_classes = CEO_ONLY

    def post(self, request, pk):
        key = idempotency_key(request)
        contract = get_or_404(Contract.objects, pk)
        return _created(s.AmendmentSerializer,
                        services.add_amendment(contract, _valid(s.AmendmentWriteSerializer, request), key))


class ContractStagesView(APIView):
    permission_classes = CEO_ONLY

    def post(self, request, pk):
        key = idempotency_key(request)
        contract = get_or_404(Contract.objects, pk)
        return _created(s.StageSerializer, services.add_stage(contract, _valid(s.StageWriteSerializer, request), key))


class ProjectBudgetsView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request, pk):
        project = get_or_404(Project.objects, pk)
        return Response({"results": s.BudgetSerializer(project.budgets.order_by("-version"), many=True).data})

    def post(self, request, pk):
        key = idempotency_key(request)
        project = get_or_404(Project.objects, pk)
        data = _valid(s.BudgetWriteSerializer, request)
        return _created(s.BudgetSerializer, services.create_budget(
            project, data.get("lines", []), data.get("warn_threshold_pct"), key))


class BudgetDetailView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request, pk):
        return Response(s.BudgetSerializer(get_or_404(Budget.objects, pk)).data)

    def patch(self, request, pk):
        budget = get_or_404(Budget.objects, pk)
        data = _valid(s.BudgetWriteSerializer, request)
        budget = services.update_budget(budget, data.get("lines"), data.get("warn_threshold_pct"))
        return Response(s.BudgetSerializer(budget).data)


class BudgetApproveView(APIView):
    permission_classes = CEO_ONLY

    @idempotent
    def post(self, request, pk):
        get_or_404(Budget.objects, pk)
        return Response(s.BudgetSerializer(services.approve_budget(pk)).data)


class ProjectBudgetStatusView(APIView):
    """Лимит, занятость и остаток по каждой статье действующего бюджета."""

    permission_classes = CEO_ONLY

    def get(self, request, pk):
        project = get_or_404(Project.objects, pk)
        budget = selectors.approved_budget(project.pk)
        items = []
        for item in BudgetItem.values:
            check = services.check_budget(project.pk, item, 0)
            if not check.has_budget and check.occupied == 0:
                continue
            items.append({"budget_item": item, "limit": str(check.limit), "occupied": str(check.occupied),
                          "available": str(check.available), "state": check.state})
        return Response({"budget_id": str(budget.pk) if budget else None,
                         "version": budget.version if budget else None,
                         "warn_threshold_pct": budget.warn_threshold_pct if budget else None, "items": items})


def _money(v):
    if isinstance(v, dict):
        return {k: _money(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_money(x) for x in v]
    if isinstance(v, Decimal):
        return str(v.quantize(Decimal("0.01")))
    if hasattr(v, "hex") and not isinstance(v, (str, bytes)):
        return str(v)
    return v


class ProjectFinanceView(APIView):
    """Карточка проекта T1 (канон §9.5, D-39): бюджет, расходы и резервы по статьям в TJS. Только CEO."""

    permission_classes = CEO_ONLY

    def get(self, request, pk):
        project = get_or_404(Project.objects, pk)
        return Response(_money(services.project_finance(project)))


class ProjectOverrunsView(APIView):
    permission_classes = CEO_ONLY

    def get(self, request, pk):
        project = get_or_404(Project.objects, pk)
        qs = BudgetOverrunApproval.objects.filter(project=project).order_by("-created_at")
        return Response({"results": s.OverrunSerializer(qs, many=True).data})

    def post(self, request, pk):
        key = idempotency_key(request)
        project = get_or_404(Project.objects, pk)
        data = _valid(s.OverrunWriteSerializer, request)
        return _created(s.OverrunSerializer, services.approve_overrun(
            project_id=project.pk, budget_item=data["budget_item"], amount=data["amount"], reason=data["reason"],
            payment_request_id=data.get("payment_request_id"), idempotency_key=key))
