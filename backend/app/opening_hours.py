"""Small reader for OSM opening_hours values.

Handles the common forms ("24/7", "Mo-Sa 09:00-21:00; Su off",
"10:00-22:00", "Mo-Fr 09:00-13:00,14:00-18:00"). Anything it cannot read
returns None, and the caller falls back to the doc's usual hours
(10 am to 9 pm, working doc section 5).
"""
import re
from datetime import datetime

DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
_RANGE = re.compile(r"^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})\+?$")


def _days(spec: str) -> set[int] | None:
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            if a not in DAYS or b not in DAYS:
                return None
            i, j = DAYS.index(a), DAYS.index(b)
            out.update(range(i, j + 1) if i <= j else list(range(i, 7)) + list(range(0, j + 1)))
        elif part in DAYS:
            out.add(DAYS.index(part))
        elif part == "PH":
            continue
        else:
            return None
    return out


def _ranges(spec: str) -> list[tuple[int, int]] | None:
    out = []
    for part in spec.split(","):
        m = _RANGE.match(part.strip())
        if not m:
            return None
        h1, m1, h2, m2 = map(int, m.groups())
        start, end = h1 * 60 + m1, h2 * 60 + m2
        if end <= start:
            end += 24 * 60
        out.append((start, end))
    return out


def is_open(value: str | None, when: datetime) -> bool | None:
    """True/False if the value can be read, None if not."""
    if not value:
        return None
    v = value.strip()
    if v == "24/7":
        return True
    wd, minute = when.weekday(), when.hour * 60 + when.minute
    rules: dict[int, list[tuple[int, int]] | None] = {}
    for rule in v.split(";"):
        rule = rule.strip()
        if not rule:
            continue
        m = re.match(r"^([A-Za-z,\- ]+?)\s+(.+)$", rule)
        if m and m.group(1).strip()[:2] in DAYS + ["PH"]:
            days = _days(m.group(1).replace(" ", ""))
            body = m.group(2).strip()
        else:
            days, body = set(range(7)), rule
        if days is None:
            return None
        if body in ("off", "closed"):
            for d in days:
                rules[d] = []
            continue
        ranges = _ranges(body)
        if ranges is None:
            return None
        for d in days:
            rules[d] = ranges
    # today's ranges, plus yesterday's ranges running past midnight
    for start, end in rules.get(wd, []) or []:
        if start <= minute < end:
            return True
    for start, end in rules.get((wd - 1) % 7, []) or []:
        if end > 24 * 60 and minute < end - 24 * 60:
            return True
    return False if rules else None


def open_by_default(when: datetime, open_hour: int, close_hour: int) -> bool:
    return open_hour <= when.hour < close_hour
