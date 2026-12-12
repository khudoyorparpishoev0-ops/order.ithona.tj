"""Уведомления: адресация, изоляция получателя (приложение и RLS), конфиденциальность, счётчик, Telegram-каркас."""
import json
import uuid

import pytest
from django.db import connection, transaction

from apps.core.rls import rls_context
from apps.notifications import services, telegram
from apps.notifications.models import Kind, Notification
from apps.requests import services as request_services
from apps.requests.tests.conftest import as_user, make_request
from conftest import as_owner, client_for, make_user

pytestmark = pytest.mark.django_db
URL = "/api/v1/notifications"


def own(user, **filters):
    """Уведомления пользователя, прочитанные им самим: чужие уведомления приложение прочитать не может (RLS)."""
    with as_user(user):
        return list(Notification.unscoped.filter(recipient=user, **filters).order_by("created_at"))


def kinds(user):
    return sorted(n.kind for n in own(user))


def everyone(env):
    """Все уведомления компании — суммой по каждому получателю (общего чтения у приложения нет)."""
    return [n for user in env.users.values() for n in own(user)]


def send(env, actor=None, **kwargs):
    """Уведомление создаётся внутри команды действующего пользователя — как в приложении."""
    with as_user(actor or env.requester):
        return services.notify(company_id=env.company.pk, **kwargs)


def idem():
    return {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}


def test_submit_notifies_ceo_and_decision_notifies_initiator(env):
    req = make_request(env, env.requester, amount="1000.00")
    assert everyone(env) == []  # черновик никого не уведомляет
    with as_user(env.requester):
        request_services.submit(req.pk)
    assert kinds(env.ceo) == ["REQUEST_SUBMITTED"]
    (n,) = own(env.ceo)
    assert n.params == {"number": req.number} and n.object_type == "payment_request" and n.object_id == str(req.pk)
    assert kinds(env.requester) == []
    with as_user(env.ceo):
        request_services.approve(req.pk)
    assert kinds(env.requester) == ["REQUEST_APPROVED"]
    assert kinds(env.ceo) == ["REQUEST_SUBMITTED"]  # директор не уведомляется о собственном решении
    for other in (env.cashier, env.accountant, env.engineer):
        assert kinds(other) == []


def test_budget_overrun_on_submit_warns_ceo(env):
    req = make_request(env, env.requester, amount="60000.00")  # лимит статьи MATERIALS — 50 000
    with as_user(env.requester):
        request_services.submit(req.pk)
    assert kinds(env.ceo) == ["BUDGET_EXCEEDED", "REQUEST_SUBMITTED"]
    (warn,) = own(env.ceo, kind=Kind.BUDGET_EXCEEDED)
    assert warn.severity == "WARNING" and warn.params == {"number": req.number, "budget_item": "MATERIALS"}


def test_return_notifies_initiator(env):
    req = make_request(env, env.requester, amount="1000.00")
    with as_user(env.requester):
        request_services.submit(req.pk)
    with as_user(env.ceo):
        request_services.return_for_rework(req.pk, "Уточните модель")
    assert kinds(env.requester) == ["REQUEST_RETURNED"]


def test_no_amounts_in_notifications(env):
    req = make_request(env, env.requester, amount="60000.00")
    with as_user(env.requester):
        request_services.submit(req.pk)
    found = everyone(env)
    assert found
    for n in found:
        dump = json.dumps(n.params)
        assert "60000" not in dump and "amount" not in dump
    with pytest.raises(ValueError):
        send(env, recipient_ids=[env.ceo.pk], kind=Kind.REQUEST_SUBMITTED, params={"amount": "1.00"})


def test_api_user_sees_only_own_and_counter_is_own(env, api_client_for):
    services.notify(company_id=env.company.pk, recipient_ids=[env.ceo.pk, env.cashier.pk],
                    kind=Kind.DOCUMENTS_TO_VERIFY, params={"number": 7})
    services.notify(company_id=env.company.pk, recipient_ids=[env.ceo.pk], kind=Kind.CASH_DISCREPANCY,
                    params={"day": "2027-01-10"})
    ceo, cashier, requester = (api_client_for(r) for r in ("CEO", "CASHIER", "REQUESTER"))
    assert ceo.get(f"{URL}/unread-count").json() == {"unread": 2}
    assert cashier.get(f"{URL}/unread-count").json() == {"unread": 1}
    assert requester.get(f"{URL}/unread-count").json() == {"unread": 0}
    assert requester.get(URL).json()["results"] == []
    mine = cashier.get(URL).json()["results"]
    assert [n["kind"] for n in mine] == ["DOCUMENTS_TO_VERIFY"] and "recipient" not in mine[0]
    ceo_ids = [n["id"] for n in ceo.get(URL).json()["results"]]
    foreign = next(i for i in ceo_ids if i != mine[0]["id"])
    # чужое уведомление неотличимо от несуществующего
    r1 = cashier.post(f"{URL}/{foreign}/read", **idem())
    r2 = cashier.post(f"{URL}/{uuid.uuid4()}/read", **idem())
    assert r1.status_code == r2.status_code == 404 and r1.json() == r2.json()
    assert cashier.post(f"{URL}/{mine[0]['id']}/read", **idem()).json()["read_at"]
    assert cashier.get(f"{URL}/unread-count").json() == {"unread": 0}
    assert ceo.get(f"{URL}/unread-count").json() == {"unread": 2}  # прочтение кассиром не трогает чужое
    assert ceo.post(f"{URL}/read-all", **idem()).json() == {"marked": 2}
    assert ceo.get(f"{URL}?unread=true").json()["results"] == []


def test_confidential_goes_only_to_ceo(env):
    # Конфиденциальное событие возникает только в команде директора; под другой ролью БД не даёт его записать.
    with pytest.raises(Exception, match="confidential_ceo_only"), transaction.atomic():
        with rls_context(env.company.pk, env.cashier.pk, "CASHIER"):
            Notification.unscoped.create(company_id=env.company.pk, recipient_id=env.ceo.pk,
                                         kind=Kind.ADJUSTMENT_REQUESTED, params={}, is_confidential=True)
    sent = send(env, actor=env.ceo, recipient_ids=[env.ceo.pk, env.cashier.pk, env.accountant.pk],
                kind=Kind.ADJUSTMENT_REQUESTED, params={"number": 3}, is_confidential=True)
    assert sent == 1 and kinds(env.cashier) == [] and kinds(env.accountant) == []
    assert [n.recipient_id for n in everyone(env)] == [env.ceo.pk]


def test_dedup_key_creates_single_row(env):
    for _ in range(3):
        send(env, recipient_ids=[env.ceo.pk], kind=Kind.SECURITY_ACCESS_DENIED,
             params={"actor_role": "CASHIER"}, dedup_key="sec:x:1")
    assert len(everyone(env)) == 1


def test_rls_recipient_only_and_content_immutable(env):
    send(env, recipient_ids=[env.ceo.pk], kind=Kind.CASH_DISCREPANCY, params={"day": "2027-01-10"})
    send(env, recipient_ids=[env.cashier.pk], kind=Kind.REQUEST_APPROVED, params={"number": 1})
    with rls_context(env.company.pk, env.cashier.pk, "CASHIER"), connection.cursor() as cur:
        cur.execute("SELECT kind FROM notifications_notification")
        assert [r[0] for r in cur.fetchall()] == ["REQUEST_APPROVED"]
        cur.execute("UPDATE notifications_notification SET read_at = now()")
        assert cur.rowcount == 1  # чужую строку обновить нельзя
    # директор тоже не читает чужие уведомления на уровне БД
    with rls_context(env.company.pk, env.ceo.pk, "CEO"), connection.cursor() as cur:
        cur.execute("SELECT kind FROM notifications_notification")
        assert [r[0] for r in cur.fetchall()] == ["CASH_DISCREPANCY"]
    with pytest.raises(Exception, match="immutable_row"), transaction.atomic():
        with rls_context(env.company.pk, env.cashier.pk, "CASHIER"), connection.cursor() as cur:
            cur.execute("UPDATE notifications_notification SET params = '{}'::jsonb")


def test_other_company_isolated(env, other_company, other_ceo):
    send(env, recipient_ids=[env.ceo.pk], kind=Kind.REQUEST_SUBMITTED, params={"number": 1})
    (note,) = own(env.ceo)
    nid = note.pk
    foreign = client_for(other_ceo)
    assert foreign.get(URL).json()["results"] == [] and foreign.get(f"{URL}/unread-count").json() == {"unread": 0}
    assert foreign.post(f"{URL}/{nid}/read", **idem()).status_code == 404
    with rls_context(other_company.pk, other_ceo.pk, "CEO"), connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM notifications_notification")
        assert cur.fetchone()[0] == 0


def test_security_event_notifies_ceo_once_per_hour(env, api_client_for):
    cashier = api_client_for("CASHIER")
    for _ in range(3):
        assert cashier.get("/api/v1/users").status_code == 404  # раздел только для директора
    (n,) = own(env.ceo, kind=Kind.SECURITY_ACCESS_DENIED)
    assert n.severity == "CRITICAL" and n.params["actor_role"] == "CASHIER" and n.object_id == str(env.cashier.pk)
    assert kinds(env.cashier) == []


def test_listener_failure_does_not_break_command(env, monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("сбой уведомлений")

    monkeypatch.setattr("apps.notifications.services.notify", boom)
    req = make_request(env, env.requester, amount="1000.00")
    with as_user(env.requester):
        request_services.submit(req.pk)
    with as_user(env.requester):
        req.refresh_from_db()
    assert req.approval_status == "SUBMITTED" and everyone(env) == []


def test_inactive_and_second_ceo_like_users_are_not_recipients(env):
    with as_owner():  # подготовка данных: пользователя создаёт администрирование, не приложение
        extra = make_user(env.company, "ACCOUNTANT", email="second.accountant@example.test")
    req = make_request(env, env.requester, amount="1000.00")
    with as_user(env.requester):
        request_services.submit(req.pk)
    assert kinds(extra) == []


def test_telegram_is_disabled_and_text_has_no_figures(env, settings):
    assert telegram.enabled() is False
    assert telegram.enqueue(env.company.pk, [env.ceo.pk], "REQUEST_SUBMITTED") is False
    settings.PLATFORM_URL = "https://finance.example.test/"
    for kind in telegram.TEXTS:
        text = telegram.render(kind)
        assert not any(ch.isdigit() for ch in text) and "https://finance.example.test/notifications" in text
    assert telegram.render("REQUEST_APPROVED") is None
    settings.NOTIFY_TELEGRAM_ENABLED = True
    with pytest.raises(NotImplementedError):
        telegram.enqueue(env.company.pk, [env.ceo.pk], "REQUEST_SUBMITTED")
