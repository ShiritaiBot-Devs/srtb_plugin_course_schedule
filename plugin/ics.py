from __future__ import annotations

from contextlib import suppress
from datetime import date, datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from icalendar import Calendar, Event, vRecur

from .constants import ALLOWED_FREQUENCIES, LOCAL_TZ, MAX_EVENTS_PER_FILE
from .errors import UserError


def _property_text(component: Event, name: str) -> str:
    value = component.get(name)
    return str(value) if value is not None else ""


def _property_ical(component: Event, name: str) -> str:
    value = component.get(name)
    if value is None:
        return ""
    try:
        return value.to_ical().decode("utf-8")
    except (AttributeError, UnicodeDecodeError):
        return str(value)


def _datetime_property(component: Event, name: str) -> tuple[str, str]:
    value = component.get(name)
    if value is None:
        return "", ""
    raw = _property_ical(component, name)
    params = getattr(value, "params", {})
    return raw, str(params.get("TZID") or "")


def _component_to_event(component: Event) -> dict[str, str]:
    event: dict[str, str] = {"RAW_ICAL": component.to_ical().decode("utf-8")}
    for name in ("SUMMARY", "LOCATION", "DESCRIPTION", "UID"):
        value = _property_text(component, name)
        if value:
            event[name] = value
    for name in ("DTSTART", "DTEND", "DTSTAMP"):
        value, tzid = _datetime_property(component, name)
        if value:
            event[name] = value
        if tzid:
            event[f"{name}_TZID"] = tzid
    rrule = _property_ical(component, "RRULE")
    if rrule:
        event["RRULE"] = rrule
    return event


def check_rrule(rule_text: str, course: str = "") -> None:
    """Raise ``UserError`` for a rule icalendar cannot read or one finer than daily.

    An unreadable rule used to be stored as escaped text and broke every later
    save and export of that member; a SECONDLY rule could exhaust memory.
    """
    if not rule_text:
        return
    course = str(course or "").strip() or "—"
    try:
        parsed = vRecur.from_ical(rule_text)
        frequency = str((parsed.get("FREQ") or [""])[0]).upper()
    except Exception as exc:
        raise UserError("ics.badRule", course=course) from exc
    if not frequency:
        raise UserError("ics.badRule", course=course)
    if frequency not in ALLOWED_FREQUENCIES:
        raise UserError("ics.ruleTooFrequent", course=course, frequency=frequency)


def _parse_ics_events(content: str) -> list[dict[str, str]]:
    try:
        calendar = Calendar.from_ical(content)
    except Exception as exc:
        raise UserError("ics.invalid") from exc

    components = list(calendar.walk("VEVENT"))
    if len(components) > MAX_EVENTS_PER_FILE:
        raise UserError("ics.tooManyEvents", limit=MAX_EVENTS_PER_FILE)
    events = [_component_to_event(component) for component in components]
    for event in events:
        check_rrule(event.get("RRULE", ""), event.get("SUMMARY", ""))
    # End time breaks ties so two classes starting together keep a fixed order;
    # every other write path sorts the same way, and course_id is a position.
    events.sort(key=lambda event: (event.get("DTSTART", ""), event.get("DTEND", "")))
    return events


def _parse_ics_datetime_obj(value: str, tzid: str | None = None) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        params = f";TZID={tzid}" if tzid else ""
        parsed = Event.from_ical(
            f"BEGIN:VEVENT\r\nDTSTART{params}:{raw}\r\nEND:VEVENT\r\n"
        ).decoded("DTSTART")
    except Exception:
        return None
    if isinstance(parsed, date) and not isinstance(parsed, datetime):
        parsed = datetime.combine(parsed, datetime.min.time())
    if not isinstance(parsed, datetime):
        return None
    if parsed.tzinfo is None:
        zone = LOCAL_TZ
        if tzid:
            with suppress(Exception):
                zone = ZoneInfo(tzid)
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(LOCAL_TZ)


def _parse_schedule_ics(content: str) -> list[dict[str, str]]:
    """Parse a whole ``.ics`` document into events (blocking; run it in a thread)."""
    return _parse_ics_events(content)


def _remove_property(component: Event, name: str) -> None:
    if name in component:
        del component[name]


def _python_datetime_value(value: str, tzid: str = "") -> date | datetime:
    raw = str(value or "").strip()
    if len(raw) == 8 and raw.isdigit():
        return datetime.strptime(raw, "%Y%m%d").date()
    formats = ("%Y%m%dT%H%M%SZ", "%Y%m%dT%H%M%S", "%Y%m%dT%H%M")
    for fmt in formats:
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if raw.endswith("Z"):
            return parsed.replace(tzinfo=timezone.utc)
        if tzid:
            try:
                return parsed.replace(tzinfo=ZoneInfo(tzid))
            except Exception:
                return parsed.replace(tzinfo=LOCAL_TZ)
        return parsed
    raise UserError("ics.badTime", value=raw)


def _event_component(event: dict[str, str]) -> Event:
    raw = event.get("RAW_ICAL")
    if raw:
        try:
            component = Event.from_ical(raw)
        except Exception:
            component = Event()
    else:
        component = Event()

    for name in (
        "UID",
        "DTSTAMP",
        "DTSTART",
        "DTEND",
        "RRULE",
        "SUMMARY",
        "LOCATION",
        "DESCRIPTION",
    ):
        _remove_property(component, name)

    component.add("UID", event.get("UID") or f"{uuid4().hex}@srtb-course-schedule")
    dtstamp = event.get("DTSTAMP") or datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%SZ"
    )
    component.add("DTSTAMP", _python_datetime_value(dtstamp))
    for name in ("DTSTART", "DTEND"):
        value = event.get(name)
        if value:
            component.add(
                name,
                _python_datetime_value(value, event.get(f"{name}_TZID", "")),
            )
    if event.get("RRULE"):
        component.add("RRULE", vRecur.from_ical(event["RRULE"]))
    for name in ("SUMMARY", "LOCATION", "DESCRIPTION"):
        if event.get(name):
            component.add(name, event[name])
    return component


def _serialize_schedule_ics(
    events: list[dict[str, str]], base_ics: str = "", calendar_name: str = ""
) -> str:
    if base_ics:
        try:
            calendar = Calendar.from_ical(base_ics)
            calendar.subcomponents = [
                component
                for component in calendar.subcomponents
                if component.name != "VEVENT"
            ]
        except Exception:
            calendar = Calendar()
    else:
        calendar = Calendar()
    if "PRODID" not in calendar:
        calendar.add("PRODID", "-//ShiritaiBot//Course Schedule//EN")
    if "VERSION" not in calendar:
        calendar.add("VERSION", "2.0")
    if "CALSCALE" not in calendar:
        calendar.add("CALSCALE", "GREGORIAN")
    if calendar_name:
        # X-WR-CALNAME is what Google Calendar, Apple Calendar and friends show
        # as the name of the imported calendar, so an exported file is labelled
        # with the member it belongs to.
        calendar["X-WR-CALNAME"] = calendar_name
    for event in events:
        calendar.add_component(_event_component(event))
    return calendar.to_ical().decode("utf-8")
