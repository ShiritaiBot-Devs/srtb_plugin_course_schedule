"""Small helpers for reading chat input."""

from __future__ import annotations

from typing import Any

# Words meaning "me" in a person argument, in both languages (input data).
OWN_QUERIES = {"", "我", "自己", "本人", "me", "self", "myself", "mine"}
# Words meaning "everyone".
ALL_QUERIES = {"all", "everyone", "everybody", "全部", "所有", "大家", "全体", "全群"}


def _is_own_query(query: str) -> bool:
    return str(query or "").strip().lower() in OWN_QUERIES


def _is_all_query(query: str) -> bool:
    return str(query or "").strip().lower() in ALL_QUERIES


def command_tail(text: str) -> str:
    """The raw text after ``/command``.

    The host binds the last ``str`` parameter to the rest of the text, but it
    splits and re-joins it with ``shlex``, which drops quotes and fails on an
    apostrophe.  Commands read the tail from ``event.text`` instead.
    """
    raw = str(text or "").strip()
    if not raw.startswith("/"):
        return raw
    parts = raw.split(maxsplit=1)
    return parts[1].strip() if len(parts) == 2 else ""


def mentions_from_segments(
    segments: Any, *, sender_id: str = "", bot_id: str = ""
) -> tuple[tuple[str, str], ...]:
    """``(user_id, displayed name)`` for every ``@`` in OneBot message segments.

    ``event.text`` only holds the text segments, so a ``@member`` argument has
    to be read here.  The bot itself, the sender and ``@all`` are left out.
    """
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for segment in segments if isinstance(segments, list) else []:
        if not isinstance(segment, dict) or segment.get("type") != "at":
            continue
        data = segment.get("data") if isinstance(segment.get("data"), dict) else {}
        user_id = str(data.get("qq") or "").strip()
        if not user_id or user_id.lower() == "all" or user_id in {bot_id, sender_id}:
            continue
        if user_id in seen:
            continue
        seen.add(user_id)
        found.append((user_id, str(data.get("name") or "").strip().lstrip("@")))
    return tuple(found)
