"""Find an importable file (``.ics`` / ``.zip``) or pasted ICS text in a message."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from .constants import MAX_ARCHIVE_BYTES, MAX_ICS_BYTES


@dataclass(frozen=True)
class Upload:
    """``kind`` is ``ics``, ``zip`` or ``text`` (ICS pasted into the message)."""

    kind: str
    name: str
    data: dict = field(default_factory=dict)  # the OneBot file segment's data
    text: str = ""
    segment: dict = field(default_factory=dict)  # the whole segment, for context.download

    @property
    def max_bytes(self) -> int:
        return MAX_ARCHIVE_BYTES if self.kind == "zip" else MAX_ICS_BYTES


def file_kind(name: str) -> str:
    suffix = PurePosixPath(str(name or "").strip().lower()).suffix
    return {".ics": "ics", ".zip": "zip"}.get(suffix, "")


def decode_ics(value: bytes | str) -> str | None:
    """ICS text from bytes or text, or None when it is not a calendar."""
    if isinstance(value, bytes):
        if len(value) > MAX_ICS_BYTES:
            return None
        try:
            text = value.decode("utf-8-sig")
        except UnicodeDecodeError:
            return None
    else:
        text = value
    text = text.strip()
    return text if "BEGIN:VCALENDAR" in text.upper() else None


def find_upload(segments: Any, text: str = "") -> Upload | None:
    """The first ``.ics``/``.zip`` file segment, else ICS text pasted in the message."""
    for segment in segments if isinstance(segments, list) else []:
        if not isinstance(segment, dict) or segment.get("type") != "file":
            continue
        data = segment.get("data") if isinstance(segment.get("data"), dict) else {}
        name = str(data.get("name") or data.get("file") or "")
        kind = file_kind(name)
        if kind:
            return Upload(kind, PurePosixPath(name.replace("\\", "/")).name, dict(data), segment=dict(segment))
    pasted = decode_ics(text or "")
    if pasted:
        return Upload("text", "schedule.ics", text=pasted)
    return None


def reply_id(segments: Any) -> str:
    """ID of the message this one replies to, or empty."""
    for segment in segments if isinstance(segments, list) else []:
        if isinstance(segment, dict) and segment.get("type") == "reply":
            data = segment.get("data") if isinstance(segment.get("data"), dict) else {}
            return str(data.get("id") or "")
    return ""
