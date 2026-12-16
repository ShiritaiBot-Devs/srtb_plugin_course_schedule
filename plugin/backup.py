"""Import and export archives: pack one chat's members into a zip, and read one back.

Two formats, both with a ``manifest.json`` (format, version, export time,
member list):

* ``ics``    - one ``schedule<QQ number>.ics`` per member.  The file name keeps
               the group-file convention, so a file can go into a phone calendar
               or back into the chat with /import_schedule for that member.
* ``backup`` - the stored records: one JSON per member (stored fields plus raw
               events) and the chat's day-off / make-up-day markers.  Restores a
               chat completely, into the same chat or another one.

Archives are read in memory only and never unpacked to disk by entry name, so
there is no zip-slip.  The declared size of every entry is checked and summed
(``zipfile`` never returns more than an entry's declared size) to stop zip
bombs.  This module only knows the formats; writing to the store is the
service's job, and every user-facing text comes in already translated.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .constants import (
    DAY_OVERRIDE_HOLIDAY,
    DAY_OVERRIDE_SHIFT,
    MAX_ARCHIVE_BYTES,
    MAX_ARCHIVE_ENTRIES,
    MAX_ARCHIVE_UNPACKED_BYTES,
    MAX_ICS_BYTES,
)
from .domain import _display_name
from .errors import UserError
from .ics import _serialize_schedule_ics

EXPORT_FORMAT_ICS = "ics"
EXPORT_FORMAT_BACKUP = "backup"

ICS_BUNDLE_FORMAT = "course-schedule-ics-bundle"
BACKUP_FORMAT = "course-schedule-backup"
ARCHIVE_VERSION = 1

MANIFEST_NAME = "manifest.json"
DAY_OVERRIDES_NAME = "day_overrides.json"
MEMBER_DIR = "members"
README_NAME = "README.txt"

# Group-file convention: ``schedule<QQ number>.ics`` names that member's schedule.
# Only this name (and the same name inside the plugin's own archives) identifies
# a member; any other name is ignored, so a date-like ``20260901.ics`` is never
# taken for a QQ number.
_MEMBER_FILE_RE = re.compile(r"schedule(\d+)\.ics", re.IGNORECASE)


def _member_id_from_filename(filename: str) -> str:
    """Return the QQ number in the group-file convention ``schedule<QQ number>.ics``.

    Files named that way belong to the member whose number they carry, so
    referencing one addresses that member instead of the uploader.  Any other
    name yields an empty string, meaning "no member in the file name".
    """
    match = _MEMBER_FILE_RE.fullmatch(Path(str(filename or "").strip()).name)
    return match.group(1) if match else ""


def _member_file_stem(user_id: str) -> str:
    """File name (without extension) used for one member inside an archive."""
    raw = str(user_id or "").strip()
    if raw.isdigit():
        return f"schedule{raw}"
    safe = "".join(
        character if character.isalnum() or character in "._-" else "_"
        for character in raw
    )[:64]
    return safe.strip("._") or "member"


def _member_ics_filename(user_id: str) -> str:
    return f"{_member_file_stem(user_id)}.ics"


def _member_events(info: Any) -> list[dict[str, Any]]:
    if not isinstance(info, dict):
        return []
    raw = info.get("events")
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict)]


def _scope_slug(scope_id: str) -> str:
    """Turn ``group:123456`` into a safe part of a download file name."""
    safe = "".join(
        character if character.isalnum() else "-"
        for character in str(scope_id or "").strip()
    ).strip("-")
    return safe or "scope"


def _member_ics_text(info: Any, calendar_name: str) -> str:
    """Serialize one member's stored schedule, labelled for calendar clients.

    ``calendar_name`` becomes ``X-WR-CALNAME``, the name calendar apps show.
    If the events cannot be serialized, the stored calendar text (the last
    imported or saved file) is exported as it is, so one bad member never
    breaks an export.
    """
    stored = str((info or {}).get("ics") or "")
    try:
        return _serialize_schedule_ics(_member_events(info), stored, calendar_name)
    except Exception as exc:
        if "BEGIN:VCALENDAR" in stored.upper():
            return stored
        raise UserError("ics.invalid") from exc


def _unique_entry_name(name: str, used: set[str]) -> str:
    """Keep two members with the same sanitized name from overwriting."""
    if name not in used:
        used.add(name)
        return name
    stem, dot, suffix = name.rpartition(".")
    index = 2
    while True:
        candidate = f"{stem or name}-{index}{dot}{suffix}" if dot else f"{name}-{index}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        index += 1


def _dump_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def _manifest_payload(
    archive_format: str,
    scope_id: str,
    members: list[dict[str, Any]],
    event_count: int,
    stamp: datetime,
) -> bytes:
    return _dump_json(
        {
            "format": archive_format,
            "version": ARCHIVE_VERSION,
            "exported_at": stamp.strftime("%Y-%m-%d %H:%M:%S%z"),
            "scope_id": str(scope_id or ""),
            "member_count": len(members),
            "event_count": event_count,
            "members": members,
        }
    )


def _zip_bytes(entries: list[tuple[str, bytes]], stamp: datetime) -> bytes:
    """Pack the entries into a zip, stamped once so one export is one moment."""
    moment = (
        stamp.year,
        stamp.month,
        stamp.day,
        stamp.hour,
        stamp.minute,
        stamp.second,
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in entries:
            item = zipfile.ZipInfo(name, date_time=moment)
            item.compress_type = zipfile.ZIP_DEFLATED
            item.external_attr = 0o644 << 16
            archive.writestr(item, payload)
    return buffer.getvalue()


def _build_ics_bundle(
    scope_id: str,
    members: dict[str, Any],
    *,
    stamp: datetime,
    readme: str,
    calendar_name: Callable[[str], str],
) -> bytes:
    """One ``schedule<QQ number>.ics`` per member, plus manifest and readme."""
    entries: list[tuple[str, bytes]] = []
    listed: list[dict[str, Any]] = []
    used: set[str] = set()
    event_total = 0
    for user_id, info in members.items():
        if not isinstance(info, dict):
            continue
        member_id = str(user_id)
        name = _display_name(info.get("name") or member_id)
        events = _member_events(info)
        filename = _unique_entry_name(_member_ics_filename(member_id), used)
        entries.append((filename, _member_ics_text(info, calendar_name(name)).encode("utf-8")))
        listed.append(
            {
                "user_id": member_id,
                "name": name,
                "file": filename,
                "event_count": len(events),
            }
        )
        event_total += len(events)
    entries.append((README_NAME, readme.encode("utf-8")))
    entries.append(
        (
            MANIFEST_NAME,
            _manifest_payload(
                ICS_BUNDLE_FORMAT, scope_id, listed, event_total, stamp
            ),
        )
    )
    return _zip_bytes(entries, stamp)


def _build_backup_archive(
    scope_id: str,
    members: dict[str, Any],
    overrides: list[dict[str, Any]],
    *,
    stamp: datetime,
    readme: str,
) -> bytes:
    """Members in their stored shape plus the scope's day markers."""
    entries: list[tuple[str, bytes]] = []
    listed: list[dict[str, Any]] = []
    used: set[str] = set()
    event_total = 0
    for user_id, info in members.items():
        if not isinstance(info, dict):
            continue
        member_id = str(user_id)
        name = _display_name(info.get("name") or member_id)
        events = _member_events(info)
        stored = {
            key: value
            for key, value in info.items()
            if key not in {"_revision", "_day_overrides", "events", "event_count"}
        }
        filename = _unique_entry_name(
            f"{MEMBER_DIR}/{_member_file_stem(member_id)}.json", used
        )
        entries.append(
            (
                filename,
                _dump_json(
                    {
                        "user_id": member_id,
                        "name": name,
                        "info": stored,
                        "events": events,
                    }
                ),
            )
        )
        listed.append(
            {
                "user_id": member_id,
                "name": name,
                "file": filename,
                "event_count": len(events),
            }
        )
        event_total += len(events)
    entries.append((DAY_OVERRIDES_NAME, _dump_json(_override_payloads(overrides))))
    entries.append((README_NAME, readme.encode("utf-8")))
    entries.append(
        (
            MANIFEST_NAME,
            _manifest_payload(BACKUP_FORMAT, scope_id, listed, event_total, stamp),
        )
    )
    return _zip_bytes(entries, stamp)


def _override_payloads(overrides: Any) -> list[dict[str, str]]:
    """Keep only the stored columns of each marker, in a stable key order."""
    rows: list[dict[str, str]] = []
    for row in overrides or []:
        if not isinstance(row, dict):
            continue
        rows.append(
            {
                "user_id": str(row.get("user_id") or ""),
                "day": str(row.get("day") or ""),
                "kind": str(row.get("kind") or ""),
                "source_day": str(row.get("source_day") or ""),
                "created_by": str(row.get("created_by") or ""),
                "created_at": str(row.get("created_at") or ""),
            }
        )
    return rows


def _decode_text(payload: bytes) -> str:
    """Decode one archive entry; the format is UTF-8 unless a tool said otherwise.

    iCalendar and JSON are UTF-8 by spec, but files exported by other tools are
    occasionally GBK.  Latin-1 never fails, so it is the last resort even though
    it garbles non-ASCII text instead of rejecting the file.
    """
    try:
        return payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        with suppress(UnicodeDecodeError, LookupError):
            return payload.decode("gbk")
        return payload.decode("latin-1")


def _read_entries(archive: zipfile.ZipFile) -> dict[str, bytes]:
    """Read every file of the archive into memory, with size guards."""
    items = [item for item in archive.infolist() if not item.is_dir()]
    if len(items) > MAX_ARCHIVE_ENTRIES:
        raise UserError("archive.tooManyEntries", limit=MAX_ARCHIVE_ENTRIES)
    entries: dict[str, bytes] = {}
    unpacked = 0
    for item in items:
        unpacked += int(item.file_size)
        if unpacked > MAX_ARCHIVE_UNPACKED_BYTES:
            raise UserError("archive.unpackedTooLarge", limit=MAX_ARCHIVE_UNPACKED_BYTES // 1024 // 1024)
        name = str(item.filename).replace("\\", "/").lstrip("/")
        if not name:
            continue
        try:
            entries[name] = archive.read(item)
        except (zipfile.BadZipFile, RuntimeError, OSError, EOFError, ValueError) as exc:
            raise UserError("archive.corrupt", file=name) from exc
    return entries


def _load_manifest(entries: dict[str, bytes]) -> dict[str, Any]:
    payload = entries.get(MANIFEST_NAME)
    if payload is None:
        return {}
    try:
        manifest = json.loads(_decode_text(payload))
    except (ValueError, UnicodeDecodeError):
        return {}
    return manifest if isinstance(manifest, dict) else {}


def _manifest_members(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    rows = manifest.get("members")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _manifest_names(manifest: dict[str, Any]) -> dict[str, str]:
    """user_id -> display name, from the manifest's member list."""
    names: dict[str, str] = {}
    for row in _manifest_members(manifest):
        user_id = str(row.get("user_id") or "").strip()
        if user_id:
            names[user_id] = _display_name(row.get("name") or user_id)
    return names


def _parse_ics_bundle(
    entries: dict[str, bytes], manifest: dict[str, Any]
) -> dict[str, Any]:
    """Collect the .ics files as ``{user_id, name, content}`` members."""
    names = _manifest_names(manifest)
    by_file = {
        str(row.get("file") or "").replace("\\", "/").lstrip("/"): str(
            row.get("user_id") or ""
        ).strip()
        for row in _manifest_members(manifest)
    }
    members: list[dict[str, Any]] = []
    skipped: list[UserError] = []
    for name, payload in entries.items():
        if not name.lower().endswith(".ics"):
            continue
        user_id = _member_id_from_filename(name) or by_file.get(name, "")
        if not user_id:
            # A hand-made or renamed file: without a QQ number there is no way to
            # tell whose schedule it is, so it is reported instead of guessed.
            skipped.append(UserError("import.skip.noQq", file=name))
            continue
        if len(payload) > MAX_ICS_BYTES:
            skipped.append(UserError("import.skip.tooLarge", file=name, limit=MAX_ICS_BYTES // 1024 // 1024))
            continue
        members.append(
            {
                "user_id": user_id,
                "name": names.get(user_id, ""),
                "file": name,
                "content": _decode_text(payload),
            }
        )
    return {
        "format": EXPORT_FORMAT_ICS,
        "scope_id": str(manifest.get("scope_id") or ""),
        "members": members,
        "day_overrides": [],
        "skipped": skipped,
    }


def _parse_day_overrides(entries: dict[str, bytes]) -> list[dict[str, str]]:
    payload = entries.get(DAY_OVERRIDES_NAME)
    if payload is None:
        return []
    try:
        rows = json.loads(_decode_text(payload))
    except (ValueError, UnicodeDecodeError):
        return []
    if not isinstance(rows, list):
        return []
    return [
        row
        for row in _override_payloads(rows)
        if row["user_id"]
        and row["day"]
        and row["kind"] in {DAY_OVERRIDE_HOLIDAY, DAY_OVERRIDE_SHIFT}
    ]


def _parse_backup_archive(
    entries: dict[str, bytes], manifest: dict[str, Any]
) -> dict[str, Any]:
    """Read the members exactly as they were stored, plus the day markers."""
    members: list[dict[str, Any]] = []
    skipped: list[UserError] = []
    for row in _manifest_members(manifest):
        user_id = str(row.get("user_id") or "").strip()
        filename = str(row.get("file") or "").replace("\\", "/").lstrip("/")
        payload = entries.get(filename)
        if payload is None and user_id:
            # Tolerate a hand-moved member file: the stem still names the QQ number.
            payload = entries.get(f"{MEMBER_DIR}/{_member_file_stem(user_id)}.json")
        if not user_id or payload is None:
            skipped.append(UserError("import.skip.missing", file=filename or user_id or "?"))
            continue
        try:
            stored = json.loads(_decode_text(payload))
        except (ValueError, UnicodeDecodeError):
            skipped.append(UserError("import.skip.badJson", file=filename))
            continue
        if not isinstance(stored, dict):
            skipped.append(UserError("import.skip.badRecord", file=filename))
            continue
        info = stored.get("info")
        members.append(
            {
                "user_id": user_id,
                "name": _display_name(
                    stored.get("name") or (info or {}).get("name") or user_id
                ),
                "file": filename,
                "info": info if isinstance(info, dict) else {},
                "events": _member_events(stored),
            }
        )
    if not members:
        raise UserError("archive.noMembers")
    return {
        "format": EXPORT_FORMAT_BACKUP,
        "scope_id": str(manifest.get("scope_id") or ""),
        "members": members,
        "day_overrides": _parse_day_overrides(entries),
        "skipped": skipped,
    }


def _read_archive(data: bytes) -> dict[str, Any]:
    """Parse one uploaded archive into members, day markers and notes.

    Blocking (run it in a thread).  Raises ``UserError`` when the payload is not
    a zip this plugin knows how to import.
    """
    if not data:
        raise UserError("archive.empty")
    if len(data) > MAX_ARCHIVE_BYTES:
        raise UserError("archive.tooLarge", limit=MAX_ARCHIVE_BYTES // 1024 // 1024)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = _read_entries(archive)
    except (zipfile.BadZipFile, OSError) as exc:
        raise UserError("archive.notZip") from exc

    manifest = _load_manifest(entries)
    archive_format = str(manifest.get("format") or "").strip()
    if archive_format == BACKUP_FORMAT:
        return _parse_backup_archive(entries, manifest)
    if archive_format == ICS_BUNDLE_FORMAT or any(
        name.lower().endswith(".ics") for name in entries
    ):
        return _parse_ics_bundle(entries, manifest)
    raise UserError("archive.unknownFormat")
