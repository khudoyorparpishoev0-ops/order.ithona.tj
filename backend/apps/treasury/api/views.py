"""REST API казначейства (docs/API_SPECIFICATION.md §7). Компания и роль — из сессии; права — в сервисах."""
import datetime as dt
import uuid
from decimal import Decimal

from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api_errors import DomainError
from apps.identity.permissions import FullSession, IsCEO
from apps.treasury import selectors, services
from apps.treasury.models import Reservation

from . import serializers as s

MAX_PAGE = 200


def out(data):
    """Деньги и курсы уходят клиенту строками: float в финансовых данных запрещён."""
    if isinstance(data, Decimal):
        return format(data, "f")
    if isinstance(data, dict):
        return {k: out(v) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [out(v) for v in data]
    return data


def ok(data, status=200):
    return Response(out(data), status=status)


def idem(request) -> str:
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if not key:
        raise DomainError("idempotency_key_required", "Требуется заголовок Idempotency-Key", status=400)
    return key[:150]


def valid(cls, request):
    ser = cls(data=request.data)
    ser.is_valid(raise_exception=True)
    return ser.validated_data


def page(request, qs, fn):
    try:
        limit = min(max(int(request.query_params.get("limit", 50)), 1), MAX_PAGE)
        offset = max(int(request.query_params.get("offset", 0)), 0)
    except ValueError as exc:
        raise DomainError("validation_error", "Неверные параметры страницы", status=400) from exc
    return ok({"results": [fn(o) for o in qs[offset:offset + limit]], "limit": limit, "offset": offset})


def ctx(request):
    return {"company_id": request.user.company_id, "actor_id": request.user.pk}


class Base(APIView):
    permission_classes = [FullSession]


class CEOOnly(APIView):
    permission_classes = [IsCEO]


# ---- счета

class MoneyAccountsView(Base):
    def get(self, request):
        u = request.user
        return page(request, selectors.visible_accounts(u.company_id, u.pk), s.account_out)

    def post(self, request):
        d = valid(s.MoneyAccountCreate, request)
        acc = services.create_money_account(**ctx(request), **d)
        return ok(s.account_out(selectors.get_account(request.user.company_id, request.user.pk, acc.pk)),
                        status=201)


class MoneyAccountView(Base):
    def get(self, request, pk):
        return ok(s.account_out(selectors.get_account(request.user.company_id, request.user.pk, pk)))


class MoneyAccountOperationsView(Base):
    def get(self, request, pk):
        u = request.user
        return page(request, selectors.account_operations(u.company_id, u.pk, pk), s.operation_out)


class OpeningBalanceView(CEOOnly):
    def post(self, request, pk):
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

class TransfersView(Base):
    def get(self, request):
        u = request.user
        qs = selectors.visible_transfers(u.company_id, u.pk)
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return page(request, qs, s.transfer_out)

    def post(self, request):
        d = valid(s.TransferCreate, request)
        t = services.create_transfer(
            **ctx(request), from_account_id=d["from_money_account_id"], to_account_id=d.get("to_money_account_id"),
            to_ceo=d["to_ceo"], amount=d["amount"], purpose=d["purpose"], comment=d["comment"], kind=d["kind"],
            payment_request_id=d.get("payment_request_id"), idempotency_key=f"transfer:{idem(request)}")
        return ok(s.transfer_out(t), status=201)


class TransferView(Base):
    def get(self, request, pk):
        return ok(s.transfer_out(selectors.get_transfer(request.user.company_id, request.user.pk, pk)))


class TransferInstantView(Base):
    def post(self, request):
        key = idem(request)
        d = valid(s.InstantTransferIn, request)
        t = services.instant_transfer(**ctx(request), from_account_id=d["from_money_account_id"],
                                      to_account_id=d["to_money_account_id"], amount=d["amount"],
                                      purpose=d["purpose"], idempotency_key=f"instant:{key}")
        return ok(s.transfer_out(t), status=201)


class TransferSendView(Base):
    def post(self, request, pk):
        return ok(s.transfer_out(services.send_transfer(**ctx(request), transfer_id=pk,
                                                              idempotency_key=idem(request))))


class TransferConfirmView(Base):
    """Подтверждение полной суммы. Иная сумма — только через report-discrepancy."""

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


class TransferDiscrepancyView(Base):
    def post(self, request, pk):
        key = idem(request)
        d = valid(s.DiscrepancyIn, request)
        t = selectors.get_transfer(request.user.company_id, request.user.pk, pk)
        if d["received_amount"] >= t.amount and t.confirm_key != key:
            raise DomainError("amount_mismatch", "Расхождение — это сумма меньше отправленной")
        return ok(s.transfer_out(services.confirm_transfer(
            **ctx(request), transfer_id=pk, received_amount=d["received_amount"], idempotency_key=key,
            to_account_id=d.get("to_money_account_id"))))


class TransferResolveView(CEOOnly):
    def post(self, request, pk):
        key = idem(request)
        d = valid(s.ResolveIn, request)
        return ok(s.transfer_out(services.resolve_discrepancy(**ctx(request), transfer_id=pk,
                                                                    idempotency_key=key, **d)))


class TransferCancelView(Base):
    def post(self, request, pk):
        return ok(s.transfer_out(services.cancel_transfer(**ctx(request), transfer_id=pk)))


# ---- сверка

class ReconciliationsView(Base):
    def get(self, request):
        u = request.user
        qs = selectors.visible_reconciliations(u.company_id, u.pk, request.query_params.get("money_account_id"))
        return page(request, qs, s.reconciliation_out)

    def post(self, request):
        key = idem(request)
        d = valid(s.ReconciliationIn, request)
        rec = services.reconcile_cash(**ctx(request), money_account_id=d["money_account_id"], day=d["date"],
                                      actual=d["actual_balance"], explanation=d["explanation"],
                                      idempotency_key=f"recon:{key}")
        return ok(s.reconciliation_out(rec), status=201)


class ReconciliationPreviewView(Base):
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


class FxExchangesView(Base):
    def get(self, request):
        u = request.user
        return page(request, selectors.visible_exchanges(u.company_id, u.pk), s.exchange_out)

    def post(self, request):
        key = idem(request)
        d = valid(s.FxIn, request)
        x = services.exchange_currency(**ctx(request), **_fx_args(d), fee=d["fee_amount"],
                                       fee_currency=d.get("fee_currency"), exchanged_at=d.get("executed_at"),
                                       comment=d["comment"], idempotency_key=f"fxapi:{key}")
        return ok(s.exchange_out(x), status=201)


class FxQuoteView(Base):
    def post(self, request):
        d = valid(s.FxIn, request)
        return ok(services.quote_exchange(**ctx(request), **_fx_args(d)))
