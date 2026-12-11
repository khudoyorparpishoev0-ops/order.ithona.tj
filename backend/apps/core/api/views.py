from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import selectors, services
from apps.core.models import CompanySettings
from apps.identity.permissions import IsCEO, RequiresFreshMFA


class CompanySettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanySettings
        fields = list(services.EDITABLE_SETTINGS)


class CompanySettingsView(APIView):
    """Настройки компании: видит и изменяет только CEO; изменение требует свежего второго фактора."""

    def get_permissions(self):
        return [IsCEO()] if self.request.method == "GET" else [IsCEO(), RequiresFreshMFA()]

    def get(self, request):
        return Response(CompanySettingsSerializer(selectors.get_settings(request.user.company_id)).data)

    def patch(self, request):
        current = selectors.get_settings(request.user.company_id)
        ser = CompanySettingsSerializer(current, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        unknown = set(request.data) - set(services.EDITABLE_SETTINGS)
        if unknown:
            raise serializers.ValidationError({name: "Неизвестная настройка" for name in sorted(unknown)})
        obj = services.update_company_settings(request.user, dict(ser.validated_data))
        return Response(CompanySettingsSerializer(obj).data)
