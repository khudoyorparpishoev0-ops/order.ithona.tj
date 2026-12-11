from rest_framework.response import Response
from rest_framework.views import APIView

from apps.counterparties import selectors, services
from apps.counterparties.models import Customer, Supplier

from .common import ALL_ROLES, get_or_404, idempotency_key, method_roles, roles_or_404
from .serializers import CustomerSerializer, SupplierSerializer


class SupplierListView(APIView):
    # Строгий вариант вопроса 35: бухгалтер читает и создаёт, изменяет только CEO.
    permission_classes = [method_roles({"GET": ("CEO", "ACCOUNTANT"), "POST": ("CEO", "ACCOUNTANT")})]

    def get(self, request):
        return Response({"results": SupplierSerializer(Supplier.objects.order_by("name"), many=True).data})

    def post(self, request):
        key = idempotency_key(request)
        ser = SupplierSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj, created = services.create_supplier(ser.validated_data, key)
        return Response(SupplierSerializer(obj).data, status=201 if created else 200)


class SupplierDetailView(APIView):
    permission_classes = [method_roles({"GET": ("CEO", "ACCOUNTANT"), "PATCH": ("CEO",)})]

    def get(self, request, pk):
        return Response(SupplierSerializer(get_or_404(Supplier.objects, pk)).data)

    def patch(self, request, pk):
        obj = get_or_404(Supplier.objects, pk)
        ser = SupplierSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        return Response(SupplierSerializer(services.update_supplier(obj, ser.validated_data)).data)


class SupplierLookupView(APIView):
    """Выбор поставщика при создании заявки: только id и название."""

    permission_classes = [roles_or_404(*ALL_ROLES)]

    def get(self, request):
        return Response({"results": list(selectors.supplier_lookup())})


class CustomerListView(APIView):
    permission_classes = [roles_or_404("CEO")]

    def get(self, request):
        return Response({"results": CustomerSerializer(Customer.objects.order_by("name"), many=True).data})

    def post(self, request):
        key = idempotency_key(request)
        ser = CustomerSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj, created = services.create_customer(ser.validated_data, key)
        return Response(CustomerSerializer(obj).data, status=201 if created else 200)


class CustomerDetailView(APIView):
    permission_classes = [roles_or_404("CEO")]

    def get(self, request, pk):
        return Response(CustomerSerializer(get_or_404(Customer.objects, pk)).data)

    def patch(self, request, pk):
        obj = get_or_404(Customer.objects, pk)
        ser = CustomerSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        return Response(CustomerSerializer(services.update_customer(obj, ser.validated_data)).data)
