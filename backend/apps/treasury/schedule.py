"""Расписание фоновых задач казначейства. Подключает владелец настроек Celery:
CELERY_BEAT_SCHEDULE.update(apps.treasury.schedule.BEAT_SCHEDULE). Без настроенного загрузчика НБТ задача
ничего не записывает (status = not_configured)."""
from celery.schedules import crontab

BEAT_SCHEDULE = {
    "treasury-load-nbt-rates": {
        "task": "apps.treasury.tasks.load_nbt_rates",
        "schedule": crontab(hour=9, minute=15),  # ежедневно, время Asia/Dushanbe (CELERY_TIMEZONE)
    },
}
