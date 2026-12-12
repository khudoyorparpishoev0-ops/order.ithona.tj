import uuid
from decimal import Decimal

from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api_helpers import roles_or_404
from apps.payables import selectors

ACCESS = [roles_or_404(*selectors.ROLES)]


def _plain(value):
    """Деньги — строкой с двумя знаками, идентификаторы — строкой; float в ответах не бывает."""
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _flag(request, name):
    raw = request.query_params.get(name)
    if raw is None:
        return None
    return raw.lower() in ("1", "true", "yes")


class PayablesView(APIView):
    permission_classes = ACCESS

    def get(self, request):
        return Response({"results": _plain(selectors.summary(overdue=_flag(request, "overdue")))})


class InvoicesView(APIView):
    permission_classes = ACCESS

    def get(self, request):
        supplier_id = request.query_params.get("supplier_id")
        if supplier_id:
            try:
                supplier_id = uuid.UUID(supplier_id)
            except ValueError as exc:
                raise NotFound() from exc
        rows = selectors.invoices(supplier_id or None, overdue=_flag(request, "overdue"))
        return Response({"results": _plain(rows)})


class SupplierCardView(APIView):
    permission_classes = ACCESS

    def get(self, request, pk):
        card = selectors.supplier_card(pk)
        if card is None:
            raise NotFound()
        return Response(_plain(card))
