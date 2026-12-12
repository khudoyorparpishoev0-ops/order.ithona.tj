import pytest

from apps.audit import hooks, services
from apps.audit.models import AuditEvent
from apps.identity import selectors as identity_selectors


@pytest.mark.django_db
def test_listener_receives_event_and_failure_does_not_break_record(company, users):
    seen = []

    def boom(event):
        AuditEvent.objects.filter(pk=event.pk).exists()
        raise RuntimeError("listener failure")

    hooks.register_listener(lambda ev: seen.append(ev.action), uid="t.ok")
    hooks.register_listener(boom, uid="t.boom")
    try:
        ev = services.record("test.hook", company_id=company.pk, actor_id=users["CEO"].pk, actor_role="CEO")
    finally:
        hooks.unregister_listener("t.ok")
        hooks.unregister_listener("t.boom")
    assert seen == ["test.hook"]
    assert AuditEvent.objects.filter(pk=ev.pk).exists()


@pytest.mark.django_db
def test_register_is_idempotent_by_uid(company):
    calls = []
    for _ in range(2):
        hooks.register_listener(lambda ev: calls.append(1), uid="t.dup")
    try:
        services.record("test.dup", company_id=company.pk)
    finally:
        hooks.unregister_listener("t.dup")
    assert calls == [1]


@pytest.mark.django_db
def test_identity_selectors_return_ids_without_secrets(company, other_company, users, company_ctx):
    assert identity_selectors.active_user_ids_by_role(company.pk, ["CEO"]) == [users["CEO"].pk]
    assert identity_selectors.active_ceo_id(company.pk) == users["CEO"].pk
    brief = identity_selectors.users_brief(company.pk, [users["CASHIER"].pk])
    assert set(brief[users["CASHIER"].pk]) == {"id", "full_name", "role", "language", "is_active"}
    assert identity_selectors.active_user_ids_by_role(other_company.pk, ["CEO"]) == []
