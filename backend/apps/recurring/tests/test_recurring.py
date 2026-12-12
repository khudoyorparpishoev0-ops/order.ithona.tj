"""Регулярные платежи: график, автоформирование заявок (T-35, T-44), лимит, права. Данные вымышленные."""
import datetime as dt
import uuid

import pytest

from apps.core.api_errors import DomainError
from apps.ledger.models import JournalEntry
from apps.recurring import services
from apps.recurring.models import RecurringOccurrence, RecurringSchedule
from apps.recurring.schedule import BEAT_SCHEDULE
from apps.recurring.tasks import generate_due_requests
from apps.requests.models import ApprovalEvent, PaymentRequest
from apps.requests.tests.conftest import D, as_user, bal
from apps.treasury.models import Reservation
from conftest import as_owner, client_for

TODAY = dt.date(2027, 3, 10)


def key():
    return f"k-{uuid.uuid4()}"


def idem():
    return {"HTTP_IDEMPOTENCY_KEY": key()}


def body(env, **extra):
    data = {"title": "Аренда офиса", "payee": "ИП Тестовый Арендодатель", "expense_category_id": env.cat["RENT"].pk,
            "amount": D("3000.00"), "approved_limit": D("3500.00"), "currency": "TJS", "periodicity": "MONTHLY",
            "pay_day": 12, "responsible_id": env.accountant.pk, "valid_from": dt.date(2027, 1, 1)}
    data.update(extra)
    return data


def approved(env, **extra):
    with as_user(env.ceo):
        s, _ = services.create_schedule(body(env, **extra), key())
        s = services.approve_schedule(s.pk)
    # дата утверждения — в прошлом относительно «сегодня» тестов
    with as_owner():
        RecurringSchedule.unscoped.filter(pk=s.pk).update(
            approved_at=dt.datetime(2027, 1, 1, 6, 0, tzinfo=dt.UTC))
    return s


def generate(env, today=TODAY):
    return services.generate_for_company(env.company.pk, today=today)


def reserve(env, req):
    return Reservation.unscoped.filter(company=env.company, payment_request_id=req.pk, status="ACTIVE").first()


def test_due_dates_clamp_and_periodicity(env):
    s = RecurringSchedule(periodicity="MONTHLY", pay_day=31, valid_from=dt.date(2027, 1, 15), valid_to=None)
    got = services.due_dates(s, dt.date(2027, 1, 1), dt.date(2027, 4, 30))
    assert [d for _, d in got] == [dt.date(2027, 1, 31), dt.date(2027, 2, 28), dt.date(2027, 3, 31),
                                   dt.date(2027, 4, 30)]
    s = RecurringSchedule(periodicity="MONTHLY", pay_day=10, valid_from=dt.date(2027, 1, 15), valid_to=None)
    assert services.due_dates(s, dt.date(2027, 1, 1), dt.date(2027, 2, 28)) == [
        (dt.date(2027, 2, 1), dt.date(2027, 2, 10))]  # первый срок не раньше начала действия
    s = RecurringSchedule(periodicity="QUARTERLY", pay_day=5, valid_from=dt.date(2027, 1, 1),
                          valid_to=dt.date(2027, 8, 1))
    assert [d for _, d in services.due_dates(s, dt.date(2027, 1, 1), dt.date(2027, 12, 31))] == [
        dt.date(2027, 1, 5), dt.date(2027, 4, 5), dt.date(2027, 7, 5)]
    s = RecurringSchedule(periodicity="YEARLY", pay_day=20, valid_from=dt.date(2027, 2, 1), valid_to=None)
    assert [d for _, d in services.due_dates(s, dt.date(2027, 1, 1), dt.date(2029, 1, 1))] == [
        dt.date(2027, 2, 20), dt.date(2028, 2, 20)]
    s = RecurringSchedule(periodicity="WEEKLY", pay_day=5, valid_from=dt.date(2027, 3, 1), valid_to=None)
    got = services.due_dates(s, dt.date(2027, 3, 1), dt.date(2027, 3, 14))
    assert got == [(dt.date(2027, 3, 1), dt.date(2027, 3, 5)), (dt.date(2027, 3, 8), dt.date(2027, 3, 12))]


def test_t44_request_within_schedule_arrives_approved_with_reserve(env):
    s = approved(env, valid_from=dt.date(2027, 3, 1))
    before = (bal(env.acc.office), JournalEntry.unscoped.filter(company=env.company).count())
    result = generate(env)
    assert result == {"schedules": 1, "created": 1, "auto_approved": 1, "errors": 0}
    occ = RecurringOccurrence.unscoped.get(schedule=s)
    assert (occ.period_start, occ.due_date, occ.auto_approved) == (dt.date(2027, 3, 1), dt.date(2027, 3, 12), True)
    req = PaymentRequest.unscoped.get(pk=occ.payment_request_id)
    assert (req.approval_status, req.approved_amount, req.payment_status) == ("APPROVED", D("3000.00"), "UNPAID")
    assert (req.responsible_id, req.approved_by_id, req.due_date) == (env.accountant.pk, env.ceo.pk, occ.due_date)
    assert reserve(env, req).amount == D("3000.00")
    event = ApprovalEvent.unscoped.get(request=req, action="APPROVED")
    assert f"графику регулярных платежей №{s.number}" in event.comment
    # система деньги не переводит: ни проводок, ни движения по счетам
    assert (bal(env.acc.office), JournalEntry.unscoped.filter(company=env.company).count()) == before


def test_t35_repeated_run_creates_no_duplicates(env):
    s = approved(env)
    first = generate(env)
    assert first["created"] == 3  # январь, февраль, март — пропущенные сроки не теряются
    for _ in range(3):
        assert generate(env)["created"] == 0
    assert generate_due_requests([str(env.company.pk)])[str(env.company.pk)]["created"] == 0
    assert RecurringOccurrence.unscoped.filter(schedule=s).count() == 3
    assert PaymentRequest.unscoped.filter(company=env.company).count() == 3
    assert Reservation.unscoped.filter(company=env.company, status="ACTIVE").count() == 3
    # следующий месяц — ровно одна новая заявка, когда до срока остаётся не больше пяти дней
    assert generate(env, dt.date(2027, 4, 6))["created"] == 0
    assert generate(env, dt.date(2027, 4, 7))["created"] == 1
    assert generate(env, dt.date(2027, 4, 7))["created"] == 0
    # ограничение БД: второй записи на (график, период) быть не может
    occ = RecurringOccurrence.unscoped.filter(schedule=s).first()
    from django.db import IntegrityError, transaction
    with pytest.raises(IntegrityError), transaction.atomic(), as_user(env.ceo):
        RecurringOccurrence.objects.create(company_id=env.company.pk, schedule=s, period_start=occ.period_start,
                                           due_date=occ.due_date, payment_request_id=occ.payment_request_id)


def test_task_without_ids_finds_companies_under_app_role(env, monkeypatch):
    """Задача без списка компаний (как из celery-beat) находит компанию и под ролью fin_app без контекста."""
    s = approved(env, valid_from=dt.date(2027, 3, 1))
    monkeypatch.setattr(services, "business_today", lambda: TODAY)
    result = generate_due_requests()
    assert result[str(env.company.pk)] == {"schedules": 1, "created": 1, "auto_approved": 1, "errors": 0}
    assert RecurringOccurrence.unscoped.filter(schedule=s).count() == 1


def test_only_approved_schedules_generate(env):
    with as_user(env.ceo):
        draft, _ = services.create_schedule(body(env), key())
    assert generate(env)["created"] == 0
    s = approved(env, title="Интернет", valid_from=dt.date(2027, 3, 1))
    with as_user(env.ceo):
        services.set_status(s.pk, "suspend", "пауза")
    assert generate(env) == {"schedules": 0, "created": 0, "auto_approved": 0, "errors": 0}
    with as_user(env.ceo):
        services.set_status(s.pk, "resume")
    assert generate(env)["created"] == 1
    with as_user(env.ceo):
        assert services.set_status(s.pk, "terminate", "договор расторгнут").status == "EXPIRED"
        with pytest.raises(DomainError):
            services.set_status(s.pk, "resume")
    assert generate(env, dt.date(2027, 4, 10))["created"] == 0
    assert PaymentRequest.unscoped.filter(company=env.company).count() == 1  # созданная заявка осталась
    assert RecurringSchedule.unscoped.get(pk=draft.pk).status == "DRAFT"


def test_schedule_expires_after_valid_to(env):
    s = approved(env, valid_from=dt.date(2027, 1, 1), valid_to=dt.date(2027, 2, 20))
    assert generate(env)["created"] == 2  # январь и февраль; март — за сроком действия
    assert RecurringSchedule.unscoped.get(pk=s.pk).status == "EXPIRED"
    assert generate(env, dt.date(2027, 4, 10))["created"] == 0


def test_material_change_requires_new_ceo_approval(env):
    s = approved(env, valid_from=dt.date(2027, 3, 1))
    with as_user(env.ceo):
        s = services.update_schedule(s.pk, {"title": "Аренда офиса (2 этаж)"})
        assert s.status == "APPROVED"  # несущественная правка
        s = services.update_schedule(s.pk, {"amount": D("3400.00")})
        assert (s.status, s.approved_by_id) == ("DRAFT", None)
    assert generate(env)["created"] == 0  # до нового утверждения заявки не формируются
    with as_user(env.ceo):
        with pytest.raises(DomainError) as exc:
            services.update_schedule(s.pk, {"amount": D("4000.00")})  # выше лимита
        assert exc.value.code == "limit_below_amount"
        services.approve_schedule(s.pk)
    with as_owner():
        RecurringSchedule.unscoped.filter(pk=s.pk).update(
            approved_at=dt.datetime(2027, 3, 1, 6, 0, tzinfo=dt.UTC))
    assert generate(env)["created"] == 1
    assert PaymentRequest.unscoped.get(company=env.company).approved_amount == D("3400.00")


def test_amount_change_within_limit_stays_approved_over_limit_needs_ceo(env):
    s = approved(env, valid_from=dt.date(2027, 3, 1))
    generate(env)
    occ = RecurringOccurrence.unscoped.get(schedule=s)
    req = PaymentRequest.unscoped.get(pk=occ.payment_request_id)
    with as_user(env.cashier), pytest.raises(DomainError) as exc:  # не ответственный
        services.change_occurrence_amount(occ.pk, amount=D("3200.00"), reason="счёт")
    assert exc.value.status_code == 404
    with as_user(env.accountant):
        _, req, outcome = services.change_occurrence_amount(occ.pk, amount=D("3200.00"), reason="Счёт за март")
    assert (outcome, req.approval_status, req.approved_amount) == ("APPROVED", "APPROVED", D("3200.00"))
    assert reserve(env, req).amount == D("3200.00")
    with as_user(env.accountant):
        _, req, outcome = services.change_occurrence_amount(occ.pk, amount=D("3600.00"), reason="Счёт вырос")
    assert (outcome, req.approval_status, req.approved_amount) == ("SUBMITTED", "SUBMITTED", None)
    assert reserve(env, req) is None  # резерв снят до решения директора
    from apps.requests import services as request_services
    with as_user(env.accountant), pytest.raises(DomainError):
        request_services.approve(req.pk)
    with as_user(env.ceo):
        req, _ = request_services.approve(req.pk)
    assert (req.approval_status, req.approved_amount) == ("APPROVED", D("3600.00"))
    assert reserve(env, req).amount == D("3600.00")


def test_over_limit_after_payment_goes_to_additional_approval(env):
    from apps.requests.tests.conftest import pay

    s = approved(env, valid_from=dt.date(2027, 3, 1), supplier_id=env.supplier.pk, payee="")
    generate(env)
    occ = RecurringOccurrence.unscoped.get(schedule=s)
    req = PaymentRequest.unscoped.get(pk=occ.payment_request_id)
    pay(env, env.cashier, req, "1000.00")
    with as_user(env.accountant):
        _, req, outcome = services.change_occurrence_amount(occ.pk, amount=D("3900.00"), reason="Доплата по счёту")
    assert outcome == "ADDITIONAL_REQUESTED"
    assert (req.approval_status, req.approved_amount, req.additional_requested_amount) == (
        "APPROVED", D("3000.00"), D("3900.00"))


def test_auto_approval_skipped_when_free_funds_insufficient(env):
    s = approved(env, valid_from=dt.date(2027, 3, 1), amount=D("900000.00"), approved_limit=D("900000.00"))
    result = generate(env)
    assert result == {"schedules": 1, "created": 1, "auto_approved": 0, "errors": 0}
    occ = RecurringOccurrence.unscoped.get(schedule=s)
    req = PaymentRequest.unscoped.get(pk=occ.payment_request_id)
    assert (req.approval_status, req.approved_amount, occ.auto_approved) == ("SUBMITTED", None, False)
    assert "insufficient_free_funds" in occ.note and reserve(env, req) is None
    assert generate(env)["created"] == 0


def test_api_roles_and_visibility(env):
    payload = {k: (str(v) if not isinstance(v, int) else v) for k, v in body(env).items()}
    for user in (env.accountant, env.cashier, env.engineer, env.requester):
        assert client_for(user).post("/api/v1/recurring-schedules", payload, format="json", **idem()).status_code == 404
    ceo = client_for(env.ceo)
    k = key()
    r = ceo.post("/api/v1/recurring-schedules", payload, format="json", HTTP_IDEMPOTENCY_KEY=k)
    assert r.status_code == 201, r.content
    sid = r.json()["id"]
    assert ceo.post("/api/v1/recurring-schedules", payload, format="json", HTTP_IDEMPOTENCY_KEY=k).json()["id"] == sid
    # черновик не виден даже ответственному
    assert client_for(env.accountant).get(f"/api/v1/recurring-schedules/{sid}").status_code == 404
    for action in ("approve", "suspend", "resume", "terminate"):
        assert client_for(env.accountant).post(f"/api/v1/recurring-schedules/{sid}/{action}", {}, format="json",
                                               **idem()).status_code == 404
    assert ceo.post(f"/api/v1/recurring-schedules/{sid}/approve", {}, format="json", **idem()).json()[
        "status"] == "APPROVED"
    assert client_for(env.accountant).get(f"/api/v1/recurring-schedules/{sid}").status_code == 200
    assert client_for(env.accountant).patch(f"/api/v1/recurring-schedules/{sid}", {"amount": "1.00"},
                                            format="json").status_code == 404
    for user in (env.cashier, env.engineer, env.requester):  # не ответственные
        c = client_for(user)
        assert c.get(f"/api/v1/recurring-schedules/{sid}").status_code == 404
        assert c.get(f"/api/v1/recurring-schedules/{sid}/occurrences").status_code == 404
        assert c.get("/api/v1/recurring-schedules").json()["results"] == []
    with as_owner():
        RecurringSchedule.unscoped.filter(pk=sid).update(
            approved_at=dt.datetime(2027, 1, 1, 6, 0, tzinfo=dt.UTC), valid_from=dt.date(2027, 3, 1))
    generate(env)
    rows = client_for(env.accountant).get(f"/api/v1/recurring-schedules/{sid}/occurrences").json()["results"]
    assert len(rows) == 1 and rows[0]["approval_status"] == "APPROVED" and rows[0]["approved_amount"] == "3000.00"
    r = client_for(env.accountant).post(f"/api/v1/recurring-occurrences/{rows[0]['id']}/amount",
                                        {"amount": "3100.00", "reason": "Счёт"}, format="json", **idem())
    assert r.status_code == 200 and r.json()["outcome"] == "APPROVED" and r.json()["approved_amount"] == "3100.00"
    assert client_for(env.cashier).post(f"/api/v1/recurring-occurrences/{rows[0]['id']}/amount",
                                        {"amount": "3100.00", "reason": "x"}, format="json",
                                        **idem()).status_code == 404


def test_other_company_isolated_and_rls(env, other_company):
    from django.db import connection

    from apps.core.rls import rls_context

    s = approved(env, valid_from=dt.date(2027, 3, 1))
    generate(env)
    assert services.generate_for_company(other_company.pk, today=TODAY)["schedules"] == 0
    with rls_context(other_company.pk, role="CEO"):
        assert RecurringSchedule.unscoped.count() == 0 and RecurringOccurrence.unscoped.count() == 0
    with rls_context(env.company.pk, env.cashier.pk, "CASHIER"):  # не ответственный: строк нет и на уровне БД
        assert RecurringSchedule.unscoped.count() == 0 and RecurringOccurrence.unscoped.count() == 0
    with rls_context(env.company.pk, env.accountant.pk, "ACCOUNTANT"):
        assert list(RecurringSchedule.unscoped.values_list("pk", flat=True)) == [s.pk]
        assert RecurringOccurrence.unscoped.count() == 1
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_class WHERE relname IN ('recurring_schedule','recurring_occurrence') "
                    "AND relrowsecurity AND relforcerowsecurity")
        assert cur.fetchone()[0] == 2


def test_beat_schedule_declared():
    entry = BEAT_SCHEDULE["recurring-generate-due-requests"]
    assert entry["task"] == generate_due_requests.name


def test_within_limit_increase_without_funds_goes_to_ceo_without_leak(env):
    s = approved(env, valid_from=dt.date(2027, 3, 1), amount=D("100000.00"), approved_limit=D("200000.00"))
    generate(env)
    occ = RecurringOccurrence.unscoped.get(schedule=s)
    with as_user(env.accountant):  # фонд TJS — 150 000: на 180 000 свободных средств нет
        _, req, outcome = services.change_occurrence_amount(occ.pk, amount=D("180000.00"), reason="Счёт")
    # ответственный получает тот же исход, что и при превышении лимита; причина ему не раскрывается
    assert (outcome, req.approval_status, req.approved_amount) == ("SUBMITTED", "SUBMITTED", None)
    assert reserve(env, req) is None
