"""REST API корректировок (docs/API_SPECIFICATION.md §10). Права проверяются в сервисах и селекторах."""
from apps.adjustments import selectors, services
from apps.adjustments.exceptions import NotFound
from apps.adjustments.policies import can_request, is_ceo
from apps.ledger.api.common import Base, ceo_idempotent, ceo_or_404, ctx, idem, idempotent, ok, page, step_up, valid

from . import serializers as s


class AdjustmentsView(Base):
    def get(self, request):
        u = request.user
        if not (is_ceo() or can_request()):
            # D-23: раздел закрыт для ролей без права запроса корректировок — 404, а не пустой список (канон §1)
            raise NotFound("Не найдено")
        qs = selectors.visible_adjustments(u.company_id, u.pk)
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return page(request, qs, s.adjustment_out)

    @idempotent
    def post(self, request):
        key = idem(request)
        d = valid(s.AdjustmentCreate, request)
        adj = services.request_adjustment(**ctx(request), idempotency_key=f"adj-req:{key}", **d)
        return ok(s.adjustment_out(adj, detail=True), status=201)


class AdjustmentView(Base):
    def get(self, request, pk):
        u = request.user
        return ok(s.adjustment_out(selectors.get_adjustment(u.company_id, u.pk, pk), detail=True))


class AdjustmentApproveView(Base):
    @ceo_idempotent
    def post(self, request, pk):
        ceo_or_404()
        step_up(request, self)
        idem(request)  # проведение идемпотентно по самой корректировке; заголовок обязателен по контракту
        d = valid(s.ApproveIn, request)
        adj = services.approve_adjustment(**ctx(request), adjustment_id=pk, comment=d["comment"],
                                          resolution=d["resolution"])
        return ok(s.adjustment_out(adj, detail=True))


class AdjustmentRejectView(Base):
    def post(self, request, pk):
        ceo_or_404()
        d = valid(s.RejectIn, request)
        return ok(s.adjustment_out(services.reject_adjustment(**ctx(request), adjustment_id=pk, reason=d["reason"]),
                                   detail=True))
