from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def resolve_timezone(name: str | None) -> ZoneInfo:
    """Return a valid time zone, falling back to UTC for missing/legacy values."""
    if isinstance(name, str) and name.strip():
        candidate = name.strip()
        try:
            return ZoneInfo(candidate)
        except ZoneInfoNotFoundError, ValueError, OSError:
            pass
    return ZoneInfo("UTC")


def digest_due_period(
    *,
    now: datetime,
    timezone: str | None,
    mode: str,
    digest_hour: int,
    digest_weekday: int,
) -> tuple[date, datetime] | None:
    """Return the local period date and scheduled UTC time for a due digest."""
    if mode == "daily_digest":
        kind = "daily"
    elif mode == "weekly_digest":
        kind = "weekly"
    else:
        return None

    zone = resolve_timezone(timezone)
    local_now = now.astimezone(zone)
    if local_now.hour < digest_hour:
        return None
    if kind == "weekly" and local_now.weekday() != digest_weekday:
        return None

    period_date = local_now.date()
    scheduled_local = datetime.combine(
        period_date, time(digest_hour, 0), tzinfo=local_now.tzinfo
    )
    return period_date, scheduled_local.astimezone(UTC)


def quiet_hours_defer_until(
    *,
    now: datetime,
    timezone: str | None,
    start: time | None,
    end: time | None,
) -> datetime | None:
    """Return when quiet hours end if `now` falls inside them, otherwise `None`.

    The window is evaluated in the user's local time zone and supports crossing
    midnight (for example 22:00–08:00). The returned value is timezone-aware UTC.
    """
    if start is None or end is None or start == end:
        return None

    local_now = now.astimezone(resolve_timezone(timezone))
    local_time = local_now.time()
    crosses_midnight = start > end
    if crosses_midnight:
        is_quiet = local_time >= start or local_time < end
    else:
        is_quiet = start <= local_time < end
    if not is_quiet:
        return None

    end_date = local_now.date()
    if crosses_midnight and local_time >= start:
        end_date += timedelta(days=1)
    end_local = datetime.combine(end_date, end, tzinfo=local_now.tzinfo)
    return end_local.astimezone(UTC)
