"""Turning working hours and a service duration into bookable slots."""

from datetime import date, datetime, timedelta

STEP_MIN = 15


def _minutes(value):
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def _hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def working_window(db, day):
    """(opens, closes) in minutes for a date, or None when closed."""
    weekday = date.fromisoformat(day).weekday()
    row = db.execute("SELECT * FROM working_hours WHERE weekday = ?", (weekday,)).fetchone()
    if row is None or not row["is_open"]:
        return None
    return _minutes(row["opens_at"]), _minutes(row["closes_at"])


def busy_intervals(db, day):
    rows = db.execute(
        "SELECT starts_at, ends_at FROM bookings WHERE status = 'booked' AND substr(starts_at, 1, 10) = ?",
        (day,),
    ).fetchall()
    return [(_minutes(row["starts_at"][11:]), _minutes(row["ends_at"][11:])) for row in rows]


def overlaps(start, end, intervals):
    return any(start < other_end and end > other_start for other_start, other_end in intervals)


def available_slots(db, service, day, now=None):
    """Slots for one day: inside working hours, long enough, free, and not past."""
    window = working_window(db, day)
    if window is None:
        return []
    opens, closes = window
    busy = busy_intervals(db, day)
    now = now or datetime.now()
    slots = []
    start = opens
    while start + service["duration_min"] <= closes:
        end = start + service["duration_min"]
        starts_at = f"{day} {_hhmm(start)}"
        if not overlaps(start, end, busy) and datetime.fromisoformat(starts_at) > now:
            slots.append({"starts_at": starts_at, "label": _hhmm(start)})
        start += STEP_MIN
    return slots
