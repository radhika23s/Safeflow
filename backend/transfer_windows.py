"""Time-ordered payment windows shared by case and employee analysis."""
from datetime import datetime, timedelta, timezone

WINDOW = timedelta(minutes=10)


def event_time(value):
    try:
        value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def rapid_payments(records):
    """Return the densest inclusive window, preferring the most recent tie."""
    timed = [(dt, row) for row in records
             if 10000 <= float(row.get("amount") or 0) < 50000
             and (dt := event_time(row.get("timestamp"))) is not None]
    timed.sort(key=lambda pair: pair[0])
    start = best = length = 0
    for end, (dt, _) in enumerate(timed):
        while dt - timed[start][0] > WINDOW:
            start += 1
        if end - start + 1 >= length:
            best, length = start, end - start + 1
    return [row for _, row in timed[best:best + length]] if length >= 3 else []
