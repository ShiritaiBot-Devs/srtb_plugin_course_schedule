"""Shared time-range parsing for find, the rank board and the day views.

``_parse_time_range`` understands the whole range vocabulary the chat commands
advertise: relative days, weeks and months, a single day, and
``YYYY-MM-DD..YYYY-MM-DD`` (also spelled with 至/到/~/—/to/through or extra
spaces around the separator).  Single days accept everything the day parser
does (``9.17``, ``Sep 17``, ``next monday``).  ``course_find``'s ``time_range``
argument and the rank board window both go through it, so the two features can
never disagree about what "this week" means.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from .constants import LOCAL_TZ
from .day_off import normalize_date_phrases, parse_day_token
from .errors import UserError

_RANGE_SPLIT_RE = re.compile(
    r"\s*(?:\.\.|~|～|至|到|—|-{2,}|\bto\b|\bthrough\b|\bthru\b|\buntil\b)\s*|\s+[-–]\s+",
    re.IGNORECASE,
)

_SINGLE_DAY_TOKENS = {
    "": 0,
    "today": 0,
    "今天": 0,
    "今日": 0,
    "tomorrow": 1,
    "明天": 1,
    "明日": 1,
    "yesterday": -1,
    "昨天": -1,
    "昨日": -1,
}

# Input words in both languages (data, not interface text).
_THIS_WEEK = {"thisweek", "currentweek", "week", "本周", "这周", "这一周"}
_NEXT_WEEK = {"nextweek", "下周", "下一周"}
_LAST_WEEK = {"lastweek", "prevweek", "previousweek", "上周", "上一周"}
_THIS_MONTH = {"thismonth", "currentmonth", "month", "本月", "这个月"}
_NEXT_MONTH = {"nextmonth", "下月", "下个月"}
_LAST_MONTH = {"lastmonth", "prevmonth", "previousmonth", "上月", "上个月"}


def _month_bounds(day: date, offset: int = 0) -> tuple[date, date]:
    """First and last day of the month ``offset`` months away from ``day``."""
    month_index = day.month - 1 + offset
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    start = date(year, month, 1)
    next_index = month_index + 1
    next_year = day.year + next_index // 12
    next_month = next_index % 12 + 1
    end = date(next_year, next_month, 1) - timedelta(days=1)
    return start, end


_HAS_YEAR = re.compile(r"\d{4}")


def _with_year(day: date, year: int) -> date:
    try:
        return day.replace(year=year)
    except ValueError:  # February 29
        return day.replace(year=year, day=28)


def _parse_date_token(token: str, today: date, original: str) -> date:
    normalized = str(token or "").strip().lower()
    if normalized in _SINGLE_DAY_TOKENS:
        return today + timedelta(days=_SINGLE_DAY_TOKENS[normalized])
    try:
        return date.fromisoformat(normalized)
    except ValueError:
        pass
    parsed = parse_day_token(normalized, today, roll="nearest")
    if parsed is None:
        raise UserError("range.invalid", value=original)
    return parsed


def _week_bounds(today: date, offset_weeks: int) -> tuple[date, date]:
    start = today - timedelta(days=today.weekday()) + timedelta(days=7 * offset_weeks)
    return start, start + timedelta(days=6)


def _parse_time_range(
    value: str, today: date | None = None
) -> tuple[datetime, datetime, str]:
    """Return ``(start_bound, end_bound, label)`` for a range expression.

    ``end_bound`` is exclusive and always the midnight after the last day, so a
    single day covers exactly 00:00-24:00 local time.  Raises ``UserError``.
    """
    today = today or datetime.now(LOCAL_TZ).date()
    original = str(value or "today").strip()
    normalized = normalize_date_phrases(original).strip().lower()
    compact = re.sub(r"\s+", "", normalized)

    if compact in _SINGLE_DAY_TOKENS:
        start_date = end_date = today + timedelta(days=_SINGLE_DAY_TOKENS[compact])
    elif compact in _THIS_WEEK:
        start_date, end_date = _week_bounds(today, 0)
    elif compact in _NEXT_WEEK:
        start_date, end_date = _week_bounds(today, 1)
    elif compact in _LAST_WEEK:
        start_date, end_date = _week_bounds(today, -1)
    elif compact in _THIS_MONTH:
        start_date, end_date = _month_bounds(today)
    elif compact in _NEXT_MONTH:
        start_date, end_date = _month_bounds(today, 1)
    elif compact in _LAST_MONTH:
        start_date, end_date = _month_bounds(today, -1)
    else:
        parts = [part for part in _RANGE_SPLIT_RE.split(normalized, maxsplit=1) if part]
        if len(parts) == 2:
            start_date = _parse_date_token(parts[0], today, original)
            end_date = _parse_date_token(parts[1], today, original)
            # Each end picks its own nearest year, so "9/1..1/15" in July or
            # "3/1..6/30" in December came out reversed.  An end without a year
            # is the first such day on or after the start.
            years = 0
            while end_date < start_date and not _HAS_YEAR.search(parts[1]) and years < 4:
                years += 1
                end_date = _with_year(end_date, end_date.year + 1)
        else:
            start_date = end_date = _parse_date_token(normalized, today, original)

    if end_date < start_date:
        raise UserError("range.reversed")

    start_bound = datetime.combine(start_date, time.min, tzinfo=LOCAL_TZ)
    end_bound = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=LOCAL_TZ)
    if start_date == end_date:
        label = f"{start_date:%Y-%m-%d}"
    else:
        label = f"{start_date:%Y-%m-%d}..{end_date:%Y-%m-%d}"
    return start_bound, end_bound, label