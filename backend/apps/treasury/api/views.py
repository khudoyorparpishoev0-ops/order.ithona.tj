"""REST API казначейства (docs/API_SPECIFICATION.md §7). Компания и роль — из сессии; права — в сервисах."""
import datetime as dt
import uuid

from apps.core.api_errors import DomainError
from apps.core.context import current_role
from apps.ledger.api.common import Base, ceo_idempotent, ceo_or_404, ctx, idem, idempotent, ok, page, step_up, valid
from apps.treasury import fx, selectors, services
from apps.treasury.models import Reservation

from . import serializers as s


class CEOOnly(Base):
    """Раздел только для директора: остальным ролям он не существует (404, канон)."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        ceo_or_404()


class Section(Base):
    """Раздел казначейства: ролям вне `roles` он не существует — 404, а не пустой список (D-13, RBAC_MATRIX)."""

    roles = ("CEO", "CASHIER", "ACCOUNTANT")

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if current_role() not in self.roles:
            raise DomainError("not_found", "Не найдено", status=404)


class CashSection(Section):
    """Сверка кассы: директор и кассир."""

    roles = ("CEO", "CASHIER")


# ---- счета

class MoneyAccountsView(Section):
    def get(self, request):
        u = request.user
        return page(request, selectors.visible_accounts(u.company_id, u.pk), s.account_out)

    @ceo_idempotent
    def post(self, request):
        step_up(request, self)
        d = valid(s.MoneyAccountCreate, request)
        acc = services.create_money_account(**ctx(request), **d)
        return ok(s.account_out(selectors.get_account(request.user.company_id, request.user.pk, acc.pk)),
                        status=201)


class MoneyAccountView(Section):
    def get(self, request, pk):
        return ok(s.account_out(selectors.get_account(request.user.company_id, request.user.pk, pk)))


    def patch(self, request, pk):
        ceo_or_404()
        step_up(request, self)
        d = valid(s.MoneyAccountPatch, request)
        services.update_money_account(**ctx(request), money_account_id=pk, **d)
        return ok(s.account_out(selectors.get_account(request.user.company_id, request.user.pk, pk)))


class MoneyAccountActiveView(CEOOnly):
    active = False

    def post(self, request, pk):
        step_up(request, self)
        services.set_account_active(**ctx(request), money_account_id=pk, active=self.active)
        return ok(s.account_out(selectors.get_account(request.user.company_id, request.user.pk, pk)))


class MoneyAccountOperationsView(Section):
    def get(self, request, pk):
        u = request.user
        return page(request, selectors.account_operations(u.company_id, u.pk, pk), s.operation_out)


class OpeningBalanceView(CEOOnly):
    @idempotent
    def post(self, request, pk):
        step_up(request, self)
        d = valid(s.OpeningBalanceIn, request)
        entry = services.set_opening_balance(**ctx(request), money_account_id=pk, amount=d["amount"],
                                             entry_date=d["date"], fx_rate=d.get("fx_rate"),
                                             idempotency_key=f"opening:{idem(request)}")
        return ok({"entry_id": str(entry.pk), "number": entry.number}, status=201)


class TreasurySummaryView(CEOOnly):
    def get(self, request):
        return ok({"results": selectors.treasury_summary(request.user.company_id)})


class ReservationsView(CEOOnly):
    def get(self, request):
        qs = Reservation.unscoped.filter(company_id=request.user.company_id).order_by("-created_at")
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return page(request, qs, s.reservation_out)


# ---- передачи

class TransfersView(Section):
    def get(self, request):
        u = request.user
        qs = selectors.visible_transfers(u.company_id, u.pk)
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return page(request, qs, s.transfer_out)

    @idempotent
    def post(self, request):
        d = valid(s.TransferCreate, request)
        t = services.create_transfer(
            **ctx(request), from_account_id=d["from_money_account_id"], to_account_id=d.get("to_money_account_id"),
            to_ceo=d["to_ceo"], amount=d["amount"], purpose=d["purpose"], comment=d["comment"], kind=d["kind"],
            payment_request_id=d.get("payment_request_id"), idempotency_key=f"transfer:{idem(request)}")
        return ok(s.transfer_out(t), status=201)


class TransferView(Section):
    def get(self, request, pk):
        return ok(s.transfer_out(selectors.get_transfer(request.user.company_id, request.user.pk, pk)))


class TransferInstantView(Section):
    @idempotent
    def post(self, request):
        key = idem(request)
        d = valid(s.InstantTransferIn, request)
        t = services.instant_transfer(**ctx(request), from_account_id=d["from_money_account_id"],
                                      to_account_id=d["to_money_account_id"], amount=d["amount"],
                                      purpose=d["purpose"], idempotency_key=f"instant:{key}")
        return ok(s.transfer_out(t), status=201)


class TransferSendView(Section):
    @idempotent
    def post(self, request, pk):
        return ok(s.transfer_out(services.send_transfer(**ctx(request), transfer_id=pk,
                                                              idempotency_key=idem(request))))


class TransferConfirmView(Section):
    """Подтверждение полной суммы. Иная сумма — только через report-discrepancy."""

    @idempotent
    def post(self, request, pk):
        key = idem(request)
        d = valid(s.ConfirmIn, request)
        t = selectors.get_transfer(request.user.company_id, request.user.pk, pk)
        received = d.get("received_amount")
        if received is not None and received != t.amount and t.confirm_key != key:
            raise DomainError("amount_mismatch", "Сумма отличается от отправленной: используйте report-discrepancy")
        return ok(s.transfer_out(services.confirm_transfer(
            **ctx(request), transfer_id=pk, received_amount=t.amount, idempotency_key=key,
            to_account_id=d.get("to_money_account_id"))))


class TransferDiscrepancyView(Section):
    @idempotent
    def post(self, request, pk):
        key = idem(request)
        d = valid(s.DiscrepancyIn, request)
        t = selectors.get_transfer(request.user.company_id, request.user.pk, pk)
        if d["received_amount"] >= t.amount and t.confirm_key != key:
            raise DomainError("amount_mismatch", "Расхождение — это сумма меньше отправленной")
        return ok(s.transfer_out(services.confirm_transfer(
            **ctx(request), transfer_id=pk, received_amount=d["received_amount"], idempotency_key=key,
            to_account_id=d.get("to_money_account_id"))))


class TransferResolveView(Section):
    """Решение директора по расхождению = утверждение корректировки по этой передаче (одна транзакция)."""

    @ceo_idempotent
    def post(self, request, pk):
        from apps.adjustments import selectors as adj_selectors
        from apps.adjustments import services as adjustments

        ceo_or_404()
        step_up(request, self)
        idem(request)
        d = valid(s.ResolveIn, request)
        u = request.user
        adj = adj_selectors.get_adjustment(u.company_id, u.pk, d["adjustment_id"])
        if (adj.target_type, adj.target_id) != ("transfer", pk):
            raise DomainError("not_found", "Корректировка не найдена", status=404)
        adjustments.approve_adjustment(**ctx(request), adjustment_id=adj.pk, comment=d["reason"],
                                       resolution=d["resolution"])
        return ok(s.transfer_out(selectors.get_transfer(u.company_id, u.pk, pk)))


class TransferCancelView(Section):
    def post(self, request, pk):
        return ok(s.transfer_out(services.cancel_transfer(**ctx(request), transfer_id=pk)))


# ---- сверка

class ReconciliationsView(CashSection):
    def get(self, request):
        u = request.user
        qs = selectors.visible_reconciliations(u.company_id, u.pk, request.query_params.get("money_account_id"))
        return page(request, qs, s.reconciliation_out)

    @idempotent
    def post(self, request):
        key = idem(request)
        d = valid(s.ReconciliationIn, request)
        rec = services.reconcile_cash(**ctx(request), money_account_id=d["money_account_id"], day=d["date"],
                                      actual=d["actual_balance"], explanation=d["explanation"],
                                      idempotency_key=f"recon:{key}")
        return ok(s.reconciliation_out(rec), status=201)


class ReconciliationExplainView(CashSection):
    def post(self, request, pk):
        d = valid(s.ExplainIn, request)
        note = services.explain_reconciliation(**ctx(request), reconciliation_id=pk, text=d["explanation"])
        return ok(s.reconciliation_out(note.reconciliation), status=201)


class ReconciliationAdjustmentView(CashSection):
    """Запрос на корректировку из расхождения сверки (недостача/излишек определяется знаком расхождения)."""

    @idempotent
    def post(self, request, pk):
        from apps.adjustments import services as adjustments
        from apps.adjustments.api.serializers import adjustment_out

        key = idem(request)
        d = valid(s.ExplainIn, request)
        adj = adjustments.request_adjustment(**ctx(request), target_type="cash_reconciliation", target_id=pk,
                                             reason=d["explanation"], idempotency_key=f"adj-req:{key}")
        return ok(adjustment_out(adj, detail=True), status=201)


class ReconciliationPreviewView(CashSection):
    def get(self, request):
        try:
            acc = uuid.UUID(request.query_params.get("money_account_id", ""))
            day = dt.date.fromisoformat(request.query_params.get("date", ""))
        except ValueError as exc:
            raise DomainError("validation_error", "Нужны money_account_id и date", status=400) from exc
        selectors.get_account(request.user.company_id, request.user.pk, acc)
        return ok(services.reconciliation_preview(**ctx(request), money_account_id=acc, day=day))


# ---- обмен валют

def _fx_args(d):
    return {"from_account_id": d["from_money_account_id"], "to_account_id": d["to_money_account_id"],
            "amount_from": d["from_amount"], "amount_to": d["to_amount"]}


class FxExchangesView(Section):
    def get(self, request):
        u = request.user
        return page(request, selectors.visible_exchanges(u.company_id, u.pk), s.exchange_out)

    @idempotent
    def post(self, request):
        key = idem(request)
        d = valid(s.FxIn, request)
        x = services.exchange_currency(**ctx(request), **_fx_args(d), fee=d["fee_amount"],
                                       fee_currency=d.get("fee_currency"), exchanged_at=d.get("executed_at"),
                                       comment=d["comment"], idempotency_key=f"fxapi:{key}")
        return ok(s.exchange_out(x), status=201)


class FxQuoteView(Section):
    def post(self, request):
        d = valid(s.FxIn, request)
        return ok(services.quote_exchange(**ctx(request), **_fx_args(d)))


# ---- курсы валют и переоценка

class FxRatesView(Base):
    """Курсы читают все роли (справочные данные без остатков); вводит только директор."""

    def get(self, request):
        try:
            on_date = request.query_params.get("date")
            on_date = dt.date.fromisoformat(on_date) if on_date else None
        except ValueError as exc:
            raise DomainError("validation_error", "Неверная дата", status=400) from exc
        qs = fx.list_rates(request.user.company_id, request.query_params.get("currency"), on_date)
        return page(request, qs, s.rate_out)

    def post(self, request):
        ceo_or_404()
        step_up(request, self)  # ⚑ курс влияет на оценку валютных остатков и переоценку
        return self._create(request)

    @idempotent
    def _create(self, request):
        d = valid(s.FxRateIn, request)
        row = fx.record_rate(**ctx(request), currency=d["currency"], rate=d["rate"], rate_date=d["date"])
        return ok(s.rate_out(row), status=201)


class FxRatesSyncView(CEOOnly):
    """Загрузка курса НБТ: каркас. Без настроенного загрузчика отвечает 503 fx_source_not_configured."""

    def post(self, request):
        d = valid(s.FxSyncIn, request)
        rows = fx.sync_nbt_rates(**ctx(request), on_date=d["date"])
        return ok({"results": [s.rate_out(r) for r in rows]})


class FxRevaluationsView(CEOOnly):
    def get(self, request):
        return page(request, fx.list_revaluations(request.user.company_id), s.revaluation_out)

    @idempotent
    def post(self, request):
        step_up(request, self)
        d = valid(s.RevaluationIn, request)
        rows = fx.revalue(**ctx(request), as_of=d["date"], currencies=[c.upper() for c in d.get("currencies", [])],
                          idempotency_key=f"api:{idem(request)}")
        return ok({"results": [s.revaluation_out(r) for r in rows]}, status=201)


class FxRevaluationPreviewView(CEOOnly):
    def get(self, request):
        try:
            day = dt.date.fromisoformat(request.query_params.get("date", ""))
        except ValueError as exc:
            raise DomainError("validation_error", "Нужна дата", status=400) from exc
        rows = fx.revaluation_preview(company_id=request.user.company_id, as_of=day)
        return ok({"results": [s.revaluation_preview_out(p) for p in rows]})
