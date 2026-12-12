"""Настройки модуля: расписание фоновой задачи. Воркер здесь не запускается; расписание подключает
владелец настроек Celery (CELERY_BEAT_SCHEDULE.update(apps.recurring.schedule.BEAT_SCHEDULE))."""
from celery.schedules import crontab

HORIZON_DAYS = 5  # заявка формируется за столько дней до срока оплаты

BEAT_SCHEDULE = {
    "recurring-generate-due-requests": {
        "task": "apps.recurring.tasks.generate_due_requests",
        "schedule": crontab(hour=6, minute=0),  # ежедневно, время Asia/Dushanbe (CELERY_TIMEZONE)
    },
}
