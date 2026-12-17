"""A list can say when it's needed by: a line like 'due: 2026-12-24', 'due: friday' or 'due: tomorrow'."""
import datetime as dt
import re

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DUE = re.compile(r"^\s*due:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


def parse_due(text: str, today: dt.date | None = None) -> dt.date | None:
    m = DUE.search(text)
    if not m:
        return None
    value = m.group(1).lower()
    today = today or dt.date.today()
    if value == "tomorrow":
        return today + dt.timedelta(days=1)
    if value in DAYS:
        ahead = (DAYS.index(value) - today.weekday()) % 7 or 7
        return today + dt.timedelta(days=ahead)
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None
