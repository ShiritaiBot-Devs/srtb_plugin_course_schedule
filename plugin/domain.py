"""Domain operations shared by the commands, the AI tools and the pictures.

Nothing here knows the chat language: functions that produce text take a
translator ``t(key, **params)`` (the plugin's ``self.t``), and validation
failures raise ``UserError`` with a catalog key.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from html import unescape
from typing import Any
from uuid import uuid4

from icalendar import vRecur

from .constants import DAY_OVERRIDE_HOLIDAY, DAY_OVERRIDE_SHIFT, LOCAL_TZ
from .errors import Translate, UserError
from .ics import _parse_ics_datetime_obj, check_rrule
from .occurrences import _expand_member_occurrences, _member_day_overrides


def normalize_datetime(value: str) -> str:
    """Normalize ISO/iCalendar input to local iCalendar date-time text."""
    raw = str(value or "").strip()
    parsed = _parse_ics_datetime_obj(raw)
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=LOCAL_TZ)
            parsed = parsed.astimezone(LOCAL_TZ)
        except ValueError as exc:
            raise UserError("course.badTime", value=raw) from exc
    return parsed.strftime("%Y%m%dT%H%M%S")


def make_event(
    course: str,
    start_time: str,
    end_time: str,
    *,
    location: str = "",
    description: str = "",
    rrule: str = "",
    uid: str = "",
) -> dict[str, str]:
    summary = str(course or "").strip()
    if not summary:
        raise UserError("course.nameRequired")
    start = normalize_datetime(start_time)
    end = normalize_datetime(end_time)
    start_obj = _parse_ics_datetime_obj(start)
    end_obj = _parse_ics_datetime_obj(end)
    if not start_obj or not end_obj or end_obj <= start_obj:
        raise UserError("course.endBeforeStart")
    event = {
        "UID": uid or f"{uuid4().hex}@srtb-course-schedule",
        "SUMMARY": summary,
        "DTSTART": start,
        "DTEND": end,
    }
    if location.strip():
        event["LOCATION"] = location.strip()
    if description.strip():
        event["DESCRIPTION"] = description.strip()
    if rrule.strip():
        rule_text = rrule.strip()
        try:
            parsed_rule = vRecur.from_ical(rule_text)
        except Exception as exc:
            raise UserError("course.badRrule", value=rule_text) from exc
        if not parsed_rule.get("FREQ"):
            raise UserError("course.rruleNeedsFreq")
        check_rrule(rule_text, summary)
        event["RRULE"] = rule_text
    return event


def _format_duration_minutes(minutes: int, t: Translate) -> str:
    minutes = max(0, int(minutes))
    hours, remainder = divmod(minutes, 60)
    if hours and remainder:
        return t("duration.hoursMinutes", hours=hours, minutes=remainder)
    if hours:
        return t("duration.hours", count=hours)
    return t("duration.minutes", count=minutes)


def _format_remaining(delta: timedelta, t: Translate) -> str:
    seconds = max(0, int(delta.total_seconds()))
    minutes = (seconds + 59) // 60
    if minutes < 1:
        return t("duration.underMinute")
    days, minutes = divmod(minutes, 24 * 60)
    if days:
        hours, remainder = divmod(minutes, 60)
        if hours and remainder:
            return t("duration.daysHoursMinutes", days=days, hours=hours, minutes=remainder)
        if hours:
            return t("duration.daysHours", days=days, hours=hours)
        if remainder:
            return t("duration.daysMinutes", days=days, minutes=remainder)
        return t("duration.days", count=days)
    return _format_duration_minutes(minutes, t)


def _daily_row_course(occurrence: dict[str, Any] | None, t: Translate) -> tuple[str, str]:
    if not occurrence:
        return t("day.noCourse"), ""
    course = str(occurrence.get("SUMMARY") or "").strip() or t("course.untitled")
    location = str(occurrence.get("LOCATION") or "").strip()
    return course, location


def _display_name(value: Any) -> str:
    """Normalize names returned as HTML entities or UTF-16 surrogate pairs."""
    name = unescape(str(value or ""))
    try:
        return name.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeError:
        return name


def daily_member_rows(
    members: dict[str, Any],
    target: date,
    t: Translate,
    *,
    now: datetime | None = None,
    member_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Build one status row for each member on a selected calendar day.

    For today, rows are ordered as active, upcoming, finished, and no class.
    Future dates use a countdown to their first class; past dates are shown
    as completed static plans because a live countdown would be misleading.
    """
    current = now or datetime.now(LOCAL_TZ)
    if current.tzinfo is None:
        current = current.replace(tzinfo=LOCAL_TZ)
    else:
        current = current.astimezone(LOCAL_TZ)
    selected = list(members) if member_ids is None else list(member_ids)
    is_today = target == current.date()
    start_bound = datetime.combine(target, time.min, tzinfo=LOCAL_TZ)
    end_bound = start_bound + timedelta(days=1)
    result: list[dict[str, Any]] = []

    for user_id in selected:
        info = members.get(user_id)
        if not isinstance(info, dict):
            continue
        occurrences = _expand_member_occurrences(info, start_bound, end_bound)
        # Same start time -> the class that ends first is the one shown; this is
        # what makes the featured course on a card stable between renders.
        occurrences.sort(key=lambda item: (item["_start"], item["_end"]))
        override = _member_day_overrides(info).get(target.isoformat()) or {}
        holiday = override.get("kind") == DAY_OVERRIDE_HOLIDAY
        override_source = (
            str(override.get("source_day") or "")
            if override.get("kind") == DAY_OVERRIDE_SHIFT
            else ""
        )
        shift_note = ""
        if override_source:
            shift_note = t("day.shiftNote", source=f"{date.fromisoformat(override_source):%m-%d}")
        active = next(
            (
                item
                for item in occurrences
                if not holiday and is_today and item["_start"] <= current < item["_end"]
            ),
            None,
        )
        upcoming = next(
            (
                item
                for item in occurrences
                if not holiday
                and (
                    (is_today and item["_start"] > current)
                    or (target > current.date())
                )
            ),
            None,
        )

        if holiday:
            state = "holiday"
            featured = None
            status = t("day.status.holidayToday" if is_today else "day.status.holiday")
            countdown_label = t("day.label.holiday")
            countdown = t("day.holidayCancelled")
            progress = 0.0
            sort_time = float("inf")
            sort_priority = 3
        elif active:
            state = "active"
            featured = active
            status = t("day.status.active")
            countdown_label = t("day.label.untilEnd")
            countdown = _format_remaining(active["_end"] - current, t)
            progress = min(
                1.0,
                max(
                    0.0,
                    (current - active["_start"]).total_seconds()
                    / max(1.0, (active["_end"] - active["_start"]).total_seconds()),
                ),
            )
            sort_time = active["_start"].timestamp()
            sort_priority = 0
        elif upcoming:
            state = "upcoming"
            featured = upcoming
            status = t("day.status.upcoming")
            countdown_label = t("day.label.untilStart")
            countdown = _format_remaining(upcoming["_start"] - current, t)
            progress = 0.0
            sort_time = upcoming["_start"].timestamp()
            sort_priority = 1
        elif occurrences and target <= current.date():
            state = "finished"
            featured = occurrences[-1]
            status = t("day.status.finishedToday" if is_today else "day.status.finished")
            countdown_label = t("day.label.state")
            countdown = t("day.finishedToday" if is_today else "day.finished")
            progress = 1.0
            sort_time = -occurrences[-1]["_end"].timestamp()
            sort_priority = 2
        elif occurrences:
            state = "upcoming"
            featured = occurrences[0]
            status = t("day.status.upcoming")
            countdown_label = t("day.label.untilStart")
            countdown = _format_remaining(occurrences[0]["_start"] - current, t)
            progress = 0.0
            sort_time = occurrences[0]["_start"].timestamp()
            sort_priority = 1
        else:
            state = "none"
            featured = None
            status = t("day.status.noneToday" if is_today else "day.status.none")
            countdown_label = t("day.label.state")
            countdown = t("day.restDay")
            progress = 0.0
            sort_time = float("inf")
            sort_priority = 3

        course, location = _daily_row_course(featured, t)
        if holiday:
            course = t("day.holidayCourse")
            location = ""
            duration_minutes = 0
            duration = "—"
            time_text = t("day.holidayTime")
        elif featured:
            duration_minutes = max(
                1, round((featured["_end"] - featured["_start"]).total_seconds() / 60)
            )
            duration = _format_duration_minutes(duration_minutes, t)
            time_text = f"{featured['_start']:%H:%M} - {featured['_end']:%H:%M}"
            if shift_note:
                time_text = f"{shift_note}   ·   {time_text}"
        else:
            duration_minutes = 0
            duration = "—"
            time_text = t("day.noCourseToday" if is_today else "day.noCourseThatDay")

        result.append(
            {
                "user_id": str(user_id),
                "name": _display_name(info.get("name") or user_id),
                "status": status,
                "status_key": state,
                "course": course,
                "location": location,
                "time": time_text,
                "duration": duration,
                "duration_minutes": duration_minutes,
                "countdown_label": countdown_label,
                "countdown": countdown,
                "progress": progress,
                "course_count": 0 if holiday else len(occurrences),
                "override_kind": str(override.get("kind") or ""),
                "override_source": override_source,
                "override_note": shift_note,
                "sort_priority": sort_priority,
                "sort_time": sort_time,
            }
        )

    return sorted(
        result,
        key=lambda row: (
            row["sort_priority"],
            row["sort_time"],
            str(row["name"]).casefold(),
            row["user_id"],
        ),
    )


# A member is folded whenever the day holds no class left for them: none at
# all, on holiday, or already finished.  This is a property of the member's day,
# not of the date being viewed, so it applies to today, tomorrow and any other
# day alike.
_FOLDED_STATUS_KEYS = frozenset({"finished", "none", "holiday"})


def split_folded_rows(
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split member rows into the cards to show and the members to fold away.

    Anyone with nothing left on the day — no class, on holiday, or all classes
    over — becomes a compact avatar cell below the cards instead of taking a
    full card of their own.  The cards therefore show who still has something
    coming, and the strip shows who is free.  Both lists keep the order
    ``daily_member_rows`` produced, so the strip reads as "finished first, then
    no class".
    """
    if not rows:
        return rows, []
    shown: list[dict[str, Any]] = []
    folded: list[dict[str, Any]] = []
    for row in rows:
        key = row.get("status_key")
        (folded if key in _FOLDED_STATUS_KEYS else shown).append(row)
    return shown, folded


def merge_intervals(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    """Merge overlapping or touching spans so a time slot is counted once."""
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(intervals):
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        elif end > merged[-1][1]:
            merged[-1] = (merged[-1][0], end)
    return merged
