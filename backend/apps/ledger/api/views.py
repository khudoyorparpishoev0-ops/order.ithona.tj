"""REST API периодов и источника остатков (docs/API_SPECIFICATION.md §6, §24.2). Только директор."""
from apps.ledger import services
from apps.ledger.models import FiscalPeriod

from . import serializers as s
from .common import Base, ceo_or_404, ctx, idem, ok, page, step_up, valid


class PeriodsView(Base):
    def get(self, request):
        ceo_or_404()
        qs = FiscalPeriod.unscoped.filter(company_id=request.user.company_id).order_by("-start_date", "period_type")
        if request.query_params.get("type"):
            qs = qs.filter(period_type=request.query_params["type"])
        return page(request, qs, s.period_out)


class PeriodCloseCheckView(Base):
    def get(self, request):
        ceo_or_404()
        d = s.PeriodIn(data=request.query_params)
        d.is_valid(raise_exception=True)
        issues = services.close_check(company_id=request.user.company_id, period_type=d.validated_data["type"],
                                      start_date=d.validated_data["start"])
        return ok({"can_close": not any(i.blocking for i in issues), "issues": [i.as_dict() for i in issues]})


class PeriodCloseView(Base):
    def post(self, request):
        ceo_or_404()
        step_up(request, self)
        idem(request)  # закрытие идемпотентно по самому периоду; заголовок обязателен по контракту
        d = valid(s.PeriodIn, request)
        period = services.close_period(**ctx(request), period_type=d["type"], start_date=d["start"])
        return ok(s.period_out(period))


class PeriodReopenView(Base):
    def post(self, request, pk):
        ceo_or_404()
        step_up(request, self)
        d = valid(s.ReopenIn, request)
        return ok(s.period_out(services.reopen_period(**ctx(request), period_id=pk, reason=d["reason"])))


class OpeningSourceView(Base):
    def get(self, request):
        ceo_or_404()
        return ok(services.opening_source_state(request.user.company_id))
