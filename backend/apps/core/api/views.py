from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import backups, selectors, services
from apps.core.models import CompanySettings, Currency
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


class CurrencyListView(APIView):
    """Справочник валют (страница настроек). Только CEO; остальным ролям ресурс не существует."""

    permission_classes = [IsCEO]

    def get(self, request):
        base = request.user.company.base_currency
        rows = Currency.objects.order_by("code")
        return Response({"results": [
            {"code": c.code, "name": c.name, "is_active": c.is_active, "is_base": c.code == base} for c in rows
        ]})


class BackupStatusView(APIView):
    """Состояние резервных копий по манифестам каталога BACKUP_DIR. Только CEO. Пути сервера не раскрываются."""

    permission_classes = [IsCEO]

    def get(self, request):
        return Response(backups.status(verify=request.query_params.get("verify") == "1"))
