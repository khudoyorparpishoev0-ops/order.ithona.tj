import datetime as dt
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

BUSINESS_TZ = ZoneInfo(settings.BUSINESS_TIME_ZONE)


def business_now() -> dt.datetime:
    return timezone.now().astimezone(BUSINESS_TZ)


def business_today() -> dt.date:
    return business_now().date()


def business_date(moment: dt.datetime) -> dt.date:
    """Дата операции по времени Душанбе (день «режется» в Asia/Dushanbe)."""
    return moment.astimezone(BUSINESS_TZ).date()


def day_bounds_utc(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    """Границы бизнес-дня [начало, конец) в UTC."""
    start = dt.datetime.combine(day, dt.time.min, tzinfo=BUSINESS_TZ)
    return start.astimezone(dt.UTC), (start + dt.timedelta(days=1)).astimezone(dt.UTC)
