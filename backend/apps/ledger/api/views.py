"""REST API периодов и источника остатков (docs/API_SPECIFICATION.md §6, §24.2). Только директор."""
from apps.ledger import services
from apps.ledger.models import FiscalPeriod

from . import serializers as s
from .common import Base, ceo_idempotent, ceo_or_404, ctx, idem, ok, page, step_up, valid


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
    @ceo_idempotent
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


class SwitchOpeningSourceView(Base):
    """Атомарная замена временных остатков исторической цепочкой (канон §9.3). Только директор, свежий 2FA."""

    @ceo_idempotent
    def post(self, request):
        step_up(request, self)
        key = idem(request)
        d = valid(s.SwitchOpeningSourceIn, request)
        services.switch_opening_source(
            **ctx(request), import_batch_id=d["import_batch_id"], reason=d["reason"],
            backup_reference=d["backup_reference"], idempotency_key=f"api:{key}",
            historical_entries=[s.to_entry(e) for e in d["historical_entries"]],
            reconciliation_entries=[s.to_entry(e) for e in d["reconciliation_entries"]],
            expected_balances=d["expected_balances"])
        return ok(services.opening_source_state(request.user.company_id))


class HistoryReconciliationApproveView(Base):
    @ceo_idempotent
    def post(self, request):
        step_up(request, self)
        key = idem(request)
        d = valid(s.ReconciliationApproveIn, request)
        entries = services.approve_history_reconciliation(
            **ctx(request), items=[s.to_line(i) for i in d["items"]], reason=d["reason"], idempotency_key=key)
        return ok({"entries": [s.entry_out(e) for e in entries]}, status=201)


class HistorySummaryView(Base):
    def get(self, request):
        ceo_or_404()
        return ok(services.history_summary(request.user.company_id))


class ProvisionalBalancesView(Base):
    def get(self, request):
        ceo_or_404()
        return ok({"results": services.provisional_balances(request.user.company_id)})


class HistoryReconciliationView(Base):
    """Сверка на 31.12.2026: чтение (расчёт / факт / расхождение) и ввод фактических остатков. Только директор."""

    def get(self, request):
        ceo_or_404()
        return ok(services.history_reconciliation(request.user.company_id))

    def put(self, request):
        ceo_or_404()
        step_up(request, self)
        d = valid(s.HistoryActualsIn, request)
        services.set_history_actuals(**ctx(request), items=d["items"])
        return ok(services.history_reconciliation(request.user.company_id))
