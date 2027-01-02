"""看得懂 Google 寫在店家介紹裡的營業時間，只為了先推薦現在有開的。

    Mon, Wed-Sun: 10AM-2PM, 4-8:30PM [Exception] 2026-12-31 to 2027-01-01: Closed

看不懂就是 None，不猜。
"""

import re
from collections.abc import Iterator
from datetime import date, datetime, timedelta

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_DAY = "(?:" + "|".join(_DAYS) + ")"
_CLOCK = r"\d{1,2}(?::\d\d)?(?:AM|PM)?"
_HOURS = rf"(?:Closed|Open 24 hours|{_CLOCK}-{_CLOCK}(?:, {_CLOCK}-{_CLOCK})*)"
_DAYS_PART = rf"{_DAY}(?:-{_DAY})?(?:, {_DAY}(?:-{_DAY})?)*"
_WEEK_RE = re.compile(rf"{_DAYS_PART}: {_HOURS}(?:; {_DAYS_PART}: {_HOURS})*")
_RULE_RE = re.compile(rf"({_DAYS_PART}): ({_HOURS})")
_EXCEPTION_RE = re.compile(rf"(\d{{4}}-\d\d-\d\d)(?: to (\d{{4}}-\d\d-\d\d))?: ({_HOURS})")
_DAY_MINUTES = 24 * 60


def open_at(text: str, when: datetime) -> bool | None:
    week = _WEEK_RE.search(text)
    if week is None:
        return None
    special = text[week.end() :].split(" / ", 1)[0]  # 後面是外送、廚房的時間
    # 前後還有看不懂的
    partly = special.startswith(";") or text[: week.start()].rstrip().endswith(";")
    now = when.hour * 60 + when.minute
    today = when.date()
    # 昨天開過午夜的，現在可能還開著
    for day, minute in ((today, now), (today - timedelta(days=1), now + _DAY_MINUTES)):
        hours = _hours_on(day, week[0], special)
        if hours is None:
            if partly and day == today:
                return None
            continue
        if any(start <= minute < end for start, end in _spans(hours)):
            return True
    return False


def _hours_on(day: date, week: str, special: str) -> str | None:
    """那天的營業時間；沒寫到那一天是 None。"""
    for first, last, hours in _EXCEPTION_RE.findall(special):
        if first <= day.isoformat() <= (last or first):
            return hours
    return next(
        (hours for days, hours in _RULE_RE.findall(week) if day.weekday() in _weekdays(days)),
        None,
    )


def _weekdays(text: str) -> Iterator[int]:
    for part in text.split(", "):
        first, _, last = part.partition("-")
        start, end = _DAYS.index(first), _DAYS.index(last or first)
        yield from ((start + n) % 7 for n in range((end - start) % 7 + 1))  # 「Fri-Mon」


def _spans(hours: str) -> Iterator[tuple[int, int]]:
    if hours == "Open 24 hours":
        yield 0, _DAY_MINUTES
    elif hours != "Closed":
        for span in hours.split(", "):
            start, end = span.split("-")
            opens = _minutes(start if start[-1] == "M" else start + end[-2:])  # 「5-8PM」
            closes = _minutes(end)
            yield opens, closes if closes > opens else closes + _DAY_MINUTES


def _minutes(clock: str) -> int:
    hour, _, minute = clock[:-2].partition(":")
    return (int(hour) % 12 + (12 if clock.endswith("PM") else 0)) * 60 + int(minute or 0)
