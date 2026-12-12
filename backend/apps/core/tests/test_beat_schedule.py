"""Расписание celery-beat собирается из модулей автоматически."""
from django.conf import settings


def test_recurring_schedule_is_connected():
    entry = settings.CELERY_BEAT_SCHEDULE["recurring-generate-due-requests"]
    assert entry["task"] == "apps.recurring.tasks.generate_due_requests"
    assert settings.CELERY_TIMEZONE == "Asia/Dushanbe"


import pytest  # noqa: E402


@pytest.mark.django_db
def test_healthz_answers_without_auth_and_without_data(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200 and resp.json() == {"status": "ok"}
