"""Date argument parsing for the day-oriented commands.

Shared by /day_off and /swap_day (which mark days) and /classes (which views
one day).  The command tail is free text, so it is split into day tokens and
everything else; for the marking commands the remaining words become the
target member query.  Only tokens that really look like dates are consumed,
which keeps nicknames intact.

Chinese and English are both understood whatever the chat language: users type
whichever they like, so the word lists below are input data, not interface text.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from .constants import MAX_DAY_OVERRIDE_RANGE_DAYS
from .errors import Translate, UserError

RELATIVE_DAYS = {
    "今天": 0,
    "今日": 0,
    "today": 0,
    "now": 0,
    "明天": 1,
    "明日": 1,
    "tomorrow": 1,
    "tmr": 1,
    "tmrw": 1,
    "后天": 2,
    "後天": 2,
    "dayaftertomorrow": 2,
    "大后天": 3,
    "昨天": -1,
    "昨日": -1,
    "yesterday": -1,
    "前天": -2,
    "daybeforeyesterday": -2,
}

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

WEEKDAYS = {
    "mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2,
    "wednesday": 2, "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4,
    "friday": 4, "sat": 5, "saturday": 5, "sun": 6, "sunday": 6,
}
_CN_WEEKDAYS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
# Week offset for the prefix of a weekday: none means "the next one".
_CN_WEEK_PREFIX = {"本": 0, "这": 0, "下": 1, "下下": 2, "上": -1}
_EN_WEEK_PREFIX = {"this": 0, "next": 1, "last": -1}

# How far around the current year a year-less date is searched.  Four years is
# enough to reach a valid February 29 from any starting year.
_YEAR_SEARCH_SPAN = 4

# Words that only glue the sentence together ("10 月 11 日 上 10 月 8 日 的课",
# "Oct 11 runs Oct 8's classes", "day off on Oct 1 for Alice").
FILLER_TOKENS = {
    "上", "按", "补", "调", "换", "改成", "改到", "换成", "替换", "标记", "设成", "设为",
    "假期", "放假", "休假", "调休", "的", "的课", "课", "课程", "到", "至", "从", "把",
    "给", "为", "在", "和", "与",
    "→", "->", "=>", "=", "--",
    "on", "from", "for", "the", "as", "uses", "use", "runs", "run", "like",
}
# Range words between two spaced dates: "Oct 1 to Oct 8", "10月1日 至 10月8日".
_RANGE_WORDS = {"to", "through", "thru", "until", "till", "-", "–", "至", "到"}

_DATE_TEXT_RE = re.compile(r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?$")
_MONTH_DAY_RE = re.compile(r"^(\d{1,2})[-/.月](\d{1,2})日?$")
_CN_WEEKDAY_RE = re.compile(r"^(下下|下|上|本|这)?个?(?:周|星期|礼拜)([一二三四五六日天])$")
_EN_WEEKDAY_RE = re.compile(r"^(?:(this|next|last)_)?([a-z]+)$")
_RANGE_SPLIT_RE = re.compile(r"\s*(?:\.\.|~|～|—|至|到)\s*")
# A punctuation range marker with spaces around it still means one range:
# "10月1日 .. 10月8日" must cover the whole span, not just its two ends.
_RANGE_JOIN_RE = re.compile(r"\s*(\.\.|~|～|—)\s*")
_TOKEN_SPLIT_RE = re.compile(r"[\s,，、;；]+")
_LEADING_PARTICLE_RE = re.compile(r"^(?:上|按|补|调|到|从|把|给|为|在|换|改)+")
_TRAILING_PARTICLE_RE = re.compile(r"(?:的(?:课|课程|课程表)?|课|课程)+$")

_MONTH_NAMES = "|".join(sorted(MONTHS, key=len, reverse=True))
_WEEKDAY_NAMES = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_ORDINAL = r"(?:st|nd|rd|th)?"
# "Sep 17", "September 17th, 2026", "sep. 17 2026"
_EN_MONTH_FIRST_RE = re.compile(
    rf"\b({_MONTH_NAMES})\.?\s+(\d{{1,2}}){_ORDINAL}\b(?:,?\s*(\d{{4}})\b)?", re.IGNORECASE
)
# "17 Sep", "17th of September 2026"
_EN_DAY_FIRST_RE = re.compile(
    rf"\b(\d{{1,2}}){_ORDINAL}\s+(?:of\s+)?({_MONTH_NAMES})\b\.?(?:,?\s*(\d{{4}})\b)?",
    re.IGNORECASE,
)
_EN_WEEKDAY_PHRASE_RE = re.compile(
    rf"\b(?:(this|next|last|coming)\s+)({_WEEKDAY_NAMES})\b", re.IGNORECASE
)
_EN_RELATIVE_PHRASE_RE = re.compile(
    r"\b(?:the\s+)?day\s+(after\s+tomorrow|before\s+yesterday)\b", re.IGNORECASE
)


def normalize_date_phrases(value: str) -> str:
    """Turn multi-word English dates into single tokens the parser understands.

    ``Sep 17`` becomes ``9/17``, ``17 September 2026`` becomes ``2026-9-17``,
    ``next monday`` becomes ``next_monday`` and ``day after tomorrow`` becomes
    ``dayaftertomorrow``.  Chinese text passes through unchanged.
    """
    text = str(value or "")

    def month_first(match: re.Match) -> str:
        month, day, year = MONTHS[match[1].lower()], match[2], match[3]
        return f"{year}-{month}-{day}" if year else f"{month}/{day}"

    def day_first(match: re.Match) -> str:
        day, month, year = match[1], MONTHS[match[2].lower()], match[3]
        return f"{year}-{month}-{day}" if year else f"{month}/{day}"

    def weekday(match: re.Match) -> str:
        prefix = match[1].lower()
        name = match[2].lower()
        return name if prefix == "coming" else f"{prefix}_{name}"

    text = _EN_RELATIVE_PHRASE_RE.sub(lambda m: "day" + m[1].replace(" ", "").lower(), text)
    text = _EN_MONTH_FIRST_RE.sub(month_first, text)
    text = _EN_DAY_FIRST_RE.sub(day_first, text)
    return _EN_WEEKDAY_PHRASE_RE.sub(weekday, text)


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _year_candidates(month: int, day: int, today: date) -> list[date]:
    """Every real date with this month/day within the search span."""
    candidates: list[date] = []
    for offset in range(-_YEAR_SEARCH_SPAN, _YEAR_SEARCH_SPAN + 1):
        candidate = _safe_date(today.year + offset, month, day)
        if candidate is not None:
            candidates.append(candidate)
    return candidates


def _pick_year(candidates: list[date], today: date, roll: str) -> date | None:
    if not candidates:
        return None
    if roll == "nearest":
        # Whichever occurrence is closest to today; a tie goes to the future.
        return min(
            candidates, key=lambda item: (abs((item - today).days), item < today)
        )
    ahead = [item for item in candidates if item >= today]
    return min(ahead) if ahead else max(candidates)


def _weekday_date(weekday: int, today: date, week_offset: int | None) -> date:
    """``None`` means the next such weekday on or after today; otherwise that
    weekday in the Monday-Sunday week ``week_offset`` weeks from this one."""
    if week_offset is None:
        return today + timedelta(days=(weekday - today.weekday()) % 7)
    monday = today - timedelta(days=today.weekday())
    return monday + timedelta(days=7 * week_offset + weekday)


def parse_day_token(value: str, today: date, *, roll: str = "forward") -> date | None:
    """Parse one token as a day.

    Returns ``None`` when the token is not a date at all, and raises
    ``UserError`` when it is date-shaped but not a real day (``2026-02-30``).

    A date without a year is resolved against ``roll``:

    ``forward`` (default)
        Always points ahead, so in December ``1月3日`` means next January.  This
        is what marking a future day off wants.
    ``nearest``
        Whichever year puts the date closest to today, in either direction; a
        tie goes to the future.  Viewing a past day is as valid as viewing a
        coming one, so ``/classes`` uses this.

    Weekday names do not depend on ``roll``: a bare one is the next such day on
    or after today, ``this``/``本周`` the one in the current week, ``next``/``下周``
    and ``last``/``上周`` the ones in the next and previous week.
    """
    raw = str(value or "").strip()
    if not raw:
        return None
    lowered = raw.lower()
    relative = RELATIVE_DAYS.get(lowered)
    if relative is not None:
        return today + timedelta(days=relative)

    matched = _DATE_TEXT_RE.match(raw)
    if matched:
        year, month, day = (int(part) for part in matched.groups())
        parsed = _safe_date(year, month, day)
        if parsed is None:
            raise UserError("date.invalid", value=raw)
        return parsed

    matched = _MONTH_DAY_RE.match(raw)
    if matched:
        month, day = (int(part) for part in matched.groups())
        parsed = _pick_year(_year_candidates(month, day, today), today, roll)
        if parsed is None:
            raise UserError("date.invalid", value=raw)
        return parsed

    matched = _CN_WEEKDAY_RE.match(raw)
    if matched:
        offset = _CN_WEEK_PREFIX.get(matched[1]) if matched[1] else None
        return _weekday_date(_CN_WEEKDAYS[matched[2]], today, offset)

    matched = _EN_WEEKDAY_RE.match(lowered)
    if matched and matched[2] in WEEKDAYS:
        offset = _EN_WEEK_PREFIX.get(matched[1]) if matched[1] else None
        return _weekday_date(WEEKDAYS[matched[2]], today, offset)
    return None


def _loose_day(value: str, today: date, *, roll: str = "forward") -> date | None:
    """Parse a token that may carry particles glued to the date."""
    try:
        parsed = parse_day_token(value, today, roll=roll)
    except UserError:
        return None
    if parsed is not None:
        return parsed
    cleaned = _TRAILING_PARTICLE_RE.sub("", _LEADING_PARTICLE_RE.sub("", value.strip()))
    if not cleaned or cleaned == value.strip():
        return None
    try:
        return parse_day_token(cleaned, today, roll=roll)
    except UserError:
        return None


def _span(start: date, end: date) -> list[date]:
    if end < start:
        raise UserError("date.rangeReversed")
    span = (end - start).days + 1
    if span > MAX_DAY_OVERRIDE_RANGE_DAYS:
        raise UserError("date.rangeTooLong", limit=MAX_DAY_OVERRIDE_RANGE_DAYS)
    return [start + timedelta(days=offset) for offset in range(span)]


def _range_days(value: str, today: date, *, roll: str = "forward") -> list[date] | None:
    parts = [part for part in _RANGE_SPLIT_RE.split(str(value or "")) if part.strip()]
    if len(parts) != 2:
        return None
    start = _loose_day(parts[0], today, roll=roll)
    end = _loose_day(parts[1], today, roll=roll)
    if start is None or end is None:
        return None
    return _span(start, end)


def _token_day(token: str, today: date, roll: str) -> date | None:
    parsed = parse_day_token(token, today, roll=roll)
    return parsed if parsed is not None else _loose_day(token, today, roll=roll)


def split_day_override_args(
    value: str, today: date, *, roll: str = "forward", ranges: bool = True
) -> tuple[list[date], list[str]]:
    """Split a command tail into day tokens and the remaining words.

    ``2026-10-01``, ``10月1日``, ``Oct 1``, ``今天``, ``next monday`` and ranges
    such as ``10月1日至10月8日`` or ``Oct 1 to Oct 8`` all count as days;
    anything else is kept as a candidate member query.  A word starting with
    ``@`` is always a member.  Raises ``UserError`` on unusable dates.

    ``ranges=False`` reads an English range word as glue instead, for
    ``/swap_day Oct 11 to Oct 8`` where the two dates are a target and a source.
    """
    text = _RANGE_JOIN_RE.sub(r"\1", normalize_date_phrases(value))
    tokens = [token.strip() for token in _TOKEN_SPLIT_RE.split(text) if token.strip()]
    days: list[date] = []
    rest: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token.startswith("@"):
            rest.append(token.lstrip("@").strip())
            continue
        if token.lower() in FILLER_TOKENS or (not ranges and token.lower() in _RANGE_WORDS):
            continue
        ranged = _range_days(token, today, roll=roll)
        if ranged:
            days.extend(ranged)
            continue
        parsed = _token_day(token, today, roll)
        if parsed is None:
            rest.append(token)
            continue
        # "Oct 1 to Oct 8": an English range word joins two days into a span.
        if (
            ranges
            and index + 1 < len(tokens)
            and tokens[index].lower() in _RANGE_WORDS
            and (end := _loose_day(tokens[index + 1], today, roll=roll)) is not None
        ):
            days.extend(_span(parsed, end))
            index += 2
            continue
        days.append(parsed)
    return days, [item for item in rest if item]


def single_day_query(value: str, today: date) -> date | None:
    """Resolve the ``/classes`` argument to at most one day.

    Returns the day, or ``None`` when no argument was given (meaning today).
    Raises ``UserError`` when the argument is not a usable single day.  A
    year-less date resolves to the closest occurrence, because a past day is as
    reasonable a target as a coming one.
    """
    days, rest = split_day_override_args(value, today, roll="nearest")
    if rest:
        raise UserError("date.unrecognized", value=" ".join(rest))
    if len(days) > 1:
        raise UserError("date.oneDayOnly", count=len(days))
    return days[0] if days else None


def format_day_list(days: list[date], t: Translate) -> str:
    """Compact label for command replies: one day, a range, or a short list."""
    ordered = sorted(set(days))
    if not ordered:
        return ""
    if len(ordered) == 1:
        return f"{ordered[0]:%Y-%m-%d}"
    first, last = ordered[0], ordered[-1]
    if (last - first).days + 1 == len(ordered):
        return t("date.span", start=f"{first:%Y-%m-%d}", end=f"{last:%Y-%m-%d}")
    shown = t("common.listSeparator").join(f"{item:%Y-%m-%d}" for item in ordered[:6])
    if len(ordered) > 6:
        return t("date.listMore", items=shown)
    return shown


def relative_day_text(day: date, today: date, t: Translate) -> str:
    """Today/tomorrow/yesterday for nearby days, "in N days" beyond that."""
    delta = (day - today).days
    named = {
        0: "today", 1: "tomorrow", 2: "dayAfterTomorrow", 3: "inThreeDays",
        -1: "yesterday", -2: "dayBeforeYesterday",
    }
    if delta in named:
        return t(f"date.relative.{named[delta]}")
    if delta > 0:
        return t("date.relative.later", count=delta)
    return t("date.relative.ago", count=-delta)


def day_count_text(days: list[date], t: Translate) -> str:
    """``, 8 days`` for a multi-day reply, empty for a single day."""
    count = len(set(days))
    return t("date.dayCount", count=count) if count > 1 else ""
