"""The course schedule application service behind every command and tool.

Entry points in ``main.py`` turn a chat message or a tool call into an
``Actor`` and call one method here.  Methods return text in the chat's language
(``self.t`` follows the session's ``/lang``) and never raise for expected
failures: those are ``UserError`` keys turned into replies.
"""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from .backup import (
    EXPORT_FORMAT_BACKUP,
    EXPORT_FORMAT_ICS,
    _build_backup_archive,
    _build_ics_bundle,
    _member_ics_filename,
    _member_ics_text,
    _member_id_from_filename,
    _read_archive,
    _scope_slug,
)
from .constants import (
    DAY_OVERRIDE_ALL,
    DAY_OVERRIDE_HOLIDAY,
    DAY_OVERRIDE_SHIFT,
    LOCAL_TZ,
    MAX_COURSE_CHARS,
    MAX_DAY_OVERRIDE_RANGE_DAYS,
    MAX_DAY_OVERRIDE_SPAN_DAYS,
    MAX_DAY_OVERRIDES_PER_SCOPE,
    MAX_DESCRIPTION_CHARS,
    MAX_EVENTS_PER_FILE,
    MAX_FIND_RANGE_DAYS,
    MAX_ICS_BYTES,
    MAX_LOCATION_CHARS,
    MAX_NAME_CHARS,
    MAX_RRULE_CHARS,
)
from .day_off import (
    day_count_text,
    format_day_list,
    relative_day_text,
    single_day_query,
    split_day_override_args,
)
from .domain import (
    _display_name,
    _format_duration_minutes,
    daily_member_rows,
    make_event,
    split_folded_rows,
)
from .errors import Translate, UserError
from .files import DataPaths, write_export_file
from .ics import _parse_schedule_ics, _serialize_schedule_ics, check_rrule
from .occurrences import _event_datetimes, _expand_indexed_occurrences, _member_day_overrides
from .rank import DEFAULT_RANK_PERIOD, RANK_MAX_RANGE_DAYS, build_rank_rows
from .render import RenderContext, _draw_rows_image, rank_status_key
from .sqlite_store import ScheduleWriteConflict, SQLiteScheduleStore
from .texts import _is_all_query, _is_own_query
from .time_range import _parse_time_range
from .time_utils import _now_iso


@dataclass(frozen=True)
class Actor:
    """Who is acting, where, and with which rights.

    ``scope`` is the chat (``group:<adapter>:<group>``, ``private:…``, ``web:…``).
    ``is_manager`` is decided by the entry point: the owner, or a QQ group
    owner/admin when the ``group_admins_manage`` setting allows it.
    ``mentions`` are the ``@`` targets of the current message (bot and sender
    excluded).
    """

    scope: str
    sender_id: str
    sender_name: str = ""
    is_group: bool = False
    is_manager: bool = False
    mentions: tuple[tuple[str, str], ...] = ()
    # Tools see mentions remembered from the sender's latest message, which may
    # not be the one that started the turn, so they need the name to match.
    exact_mentions: bool = False


@dataclass
class View:
    """A rendered picture (when asked for) plus the same content as text."""

    text: str
    image: Path | None = None


@dataclass
class Export:
    filename: str
    path: Path
    text: str = ""  # the .ics itself when it is small enough to paste
    member_count: int = 0
    event_count: int = 0


@dataclass
class _Settings:
    fetch_avatars: bool = True
    rank_top_n: int = 20


# `field=status` accepts the canonical names plus words in both languages, so a
# value can be copied out of an earlier result whatever the chat language.
_STATUS_ALIASES = {
    "正在上课": "current", "当前": "current", "进行中": "current", "ongoing": "current",
    "now": "current", "in progress": "current", "未来": "future", "将要上课": "future",
    "未开始": "future", "upcoming": "future", "已结束": "past", "过去": "past",
    "finished": "past", "done": "past",
}
_ACTIONS = {
    "create": "create", "add": "create", "new": "create", "create_course": "create",
    "新增": "create", "添加": "create", "增加": "create", "新增课程": "create", "建立": "create",
    "update": "update", "edit": "update", "modify": "update", "update_course": "update",
    "修改": "update", "编辑": "update", "更改": "update", "修改课程": "update",
    "delete": "delete", "remove": "delete", "del": "delete", "delete_course": "delete",
    "删除": "delete", "移除": "delete", "删除课程": "delete",
}
_FIELDS = {
    "course": "course", "课程": "course", "课程名": "course", "课程名称": "course",
    "summary": "course", "location": "location", "地点": "location", "教室": "location",
    "room": "location", "description": "description", "备注": "description",
    "说明": "description", "note": "description", "notes": "description",
    "status": "status", "状态": "status", "date": "date", "日期": "date", "day": "date",
    "weekday": "weekday", "星期": "weekday", "周几": "weekday", "user_id": "user_id",
    "userid": "user_id", "qq": "user_id", "qq号": "user_id", "成员": "member",
    "人": "member", "member": "member", "name": "member", "昵称": "member",
    "start": "start_time", "开始": "start_time", "开始时间": "start_time",
    "start_time": "start_time", "end": "end_time", "结束": "end_time",
    "结束时间": "end_time", "end_time": "end_time", "duration": "duration",
    "时长": "duration", "duration_minutes": "duration", "rrule": "rrule",
    "重复": "rrule", "重复规则": "rrule", "来源文件": "source_file",
    "source_file": "source_file",
}
_WEEKDAY_ALIASES = {
    **{str(number): number for number in range(1, 8)},
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7,
    **{f"{prefix}{char}": number for prefix in ("周", "星期") for char, number in
       (("一", 1), ("二", 2), ("三", 3), ("四", 4), ("五", 5), ("六", 6), ("日", 7), ("天", 7))},
    "mon": 1, "monday": 1, "tue": 2, "tuesday": 2, "wed": 3, "wednesday": 3,
    "thu": 4, "thursday": 4, "fri": 5, "friday": 5, "sat": 6, "saturday": 6,
    "sun": 7, "sunday": 7,
}
_ALL_RANGE_WORDS = {"all", "全部", "所有", "任意", "*", "any", "everything"}
_FIND_MAX_ROWS = 200
# Characters kept in tool output although they are format characters: they glue
# emoji sequences together.
_KEEP_FORMAT_CHARS = {"‍", "️"}


def _clean(value: Any, limit: int = 200) -> str:
    """One line of untrusted text: no control characters or line breaks, clipped."""
    text = "".join(
        " " if unicodedata.category(char) in {"Cc", "Zl", "Zp"} else char
        for char in _display_name(value)
        if unicodedata.category(char) != "Cf" or char in _KEEP_FORMAT_CHARS
    )
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


class CourseScheduleService:
    def __init__(
        self,
        store: SQLiteScheduleStore,
        t: Translate,
        paths: DataPaths,
        settings: Callable[[], dict] | None = None,
    ) -> None:
        self.store = store
        self.t = t
        self.paths = paths
        self._settings = settings or dict
        # Replaceable in tests, so "today" can be pinned.
        self.clock: Callable[[], datetime] = lambda: datetime.now(LOCAL_TZ)

    # Helpers --------------------------------------------------------------------

    def settings(self) -> _Settings:
        raw = self._settings() or {}
        try:
            top_n = int(raw.get("rank_top_n", 20))
        except (TypeError, ValueError):
            top_n = 20
        return _Settings(
            fetch_avatars=bool(raw.get("fetch_avatars", True)),
            rank_top_n=max(5, min(50, top_n)),
        )

    def _error(self, exc: UserError | ScheduleWriteConflict) -> str:
        if isinstance(exc, ScheduleWriteConflict):
            return self.t(f"store.conflict.{exc.kind}")
        return exc.render(self.t)

    def _join(self, items: list[str]) -> str:
        return self.t("common.listSeparator").join(items)

    def _member_label(self, members: dict[str, Any], user_id: str) -> str:
        if user_id == DAY_OVERRIDE_ALL:
            return self.t("member.all")
        info = members.get(user_id) if isinstance(members, dict) else None
        name = _clean(info.get("name")) if isinstance(info, dict) else ""
        return self.t("member.label", name=name, id=user_id) if name else str(user_id)

    def _render_context(self) -> RenderContext:
        return RenderContext(
            images_dir=self.paths.images,
            avatars_dir=self.paths.avatars,
            fetch_avatars=self.settings().fetch_avatars,
            unknown_member=self.t("member.unknown"),
            empty_text=self.t("render.empty"),
            elapsed=self.t("render.elapsed"),
        )

    def _now(self) -> datetime:
        return self.clock()

    async def members(self, actor: Actor) -> dict[str, Any]:
        return await self.store.get_scope_members(actor.scope)

    # Member resolution ----------------------------------------------------------

    def _mention_target(self, actor: Actor, person: str) -> tuple[str | None, UserError | None]:
        """Resolve an unknown person from an explicit @ in the current message."""
        if not actor.mentions:
            return None, None
        query = _clean(person).casefold()
        named = [uid for uid, name in actor.mentions if name and name.casefold() == query]
        if len(named) == 1:
            return named[0], None
        if len(named) > 1:
            return None, UserError("member.mentionAmbiguous")
        if len(actor.mentions) == 1 and not actor.exact_mentions:
            return actor.mentions[0][0], None
        return None, UserError("member.mentionNotFound")

    @staticmethod
    def _mention_name(actor: Actor, user_id: str) -> str:
        for mentioned, name in actor.mentions:
            if mentioned == str(user_id) and name:
                return name
        return ""

    def _member_ids(
        self,
        members: dict[str, Any],
        person: str,
        sender_id: str,
        *,
        allow_unknown_create: bool = False,
        allow_all: bool = False,
    ) -> tuple[list[str], UserError | None]:
        query = _clean(person)
        if not query or _is_own_query(query):
            return [str(sender_id)], None
        if allow_all and _is_all_query(query):
            return [str(user_id) for user_id in members], None
        if query in members:
            return [query], None
        exact = [
            str(user_id)
            for user_id, info in members.items()
            if isinstance(info, dict) and _clean(info.get("name") or user_id).casefold() == query.casefold()
        ]
        if len(exact) == 1:
            return exact, None
        if len(exact) > 1:
            labels = "\n".join(self._member_label(members, user_id) for user_id in exact[:10])
            return [], UserError("member.ambiguous", names=labels)
        if allow_unknown_create and query.isdigit():
            return [query], None
        return [], UserError("member.notFound", name=query)

    def _resolve_person(
        self, actor: Actor, members: dict[str, Any], person: str, *, create: bool
    ) -> tuple[str | None, UserError | None]:
        """One target id for an edit, with the @-mention fallback for creation."""
        ids, error = self._member_ids(members, person, actor.sender_id, allow_unknown_create=create)
        if error and create and person:
            mentioned, mention_error = self._mention_target(actor, person)
            if mentioned:
                return mentioned, None
            if mention_error:
                return None, UserError("member.withHint", error=error, hint=mention_error)
        if error:
            return None, error
        return (ids[0] if ids else None), None

    # Import ---------------------------------------------------------------------

    async def _store_member_ics(
        self,
        scope: str,
        user_id: str,
        content: str,
        *,
        name: str = "",
        source_file: str = "",
        actor_id: str = "",
    ) -> dict[str, Any]:
        """Parse one ICS document and make it a member's whole schedule.

        Raises ``UserError`` / ``ScheduleWriteConflict``.  Parsed events keep
        their ``RAW_ICAL``, so properties the plugin does not model
        (RDATE/EXDATE, for example) survive the round trip.
        """
        text = str(content or "").strip()
        if not text:
            raise UserError("ics.empty")
        if len(text.encode("utf-8")) > MAX_ICS_BYTES:
            raise UserError("ics.tooLarge", limit=MAX_ICS_BYTES // 1024 // 1024)
        events = await asyncio.to_thread(_parse_schedule_ics, text)
        if not events:
            raise UserError("ics.noEvents")
        previous = await self.store.get_member(scope, user_id)
        current = previous if isinstance(previous, dict) else {}
        now = _now_iso()
        info = {
            key: value
            for key, value in current.items()
            if key not in {"_revision", "_day_overrides", "events", "event_count", "schedule"}
        }
        # An existing name wins: a renamed member keeps that name when a file is
        # imported over their schedule.
        info.update(
            {
                "name": current.get("name") or name or user_id,
                "updated_at": now,
                "schedule_updated_at": now,
                "last_modified_at": now,
                "last_modified_by": actor_id,
                "source": "ics",
                "source_file": source_file,
                "event_count": len(events),
                "events": events,
                "ics": text,
            }
        )
        if actor_id:
            info["uploader_id"] = actor_id
        await self.store.put_member(
            scope, user_id, info, expected_revision=int(current.get("_revision") or 0)
        )
        return {
            "user_id": user_id,
            "name": _display_name(info["name"]),
            "event_count": len(events),
            "created": not current,
        }

    def import_denied(self, actor: Actor, filename: str, *, archive: bool = False) -> str | None:
        """The refusal for this import, or None; checked before anything is downloaded."""
        if archive:
            return None if actor.is_manager else self.t("import.archiveNeedsManager")
        target = _member_id_from_filename(filename) or actor.sender_id
        if target != actor.sender_id:
            if not actor.is_group:
                return self.t("import.privateSelfOnly")
            if not actor.is_manager:
                return self.t("import.othersNeedManager")
        return None

    async def import_ics(self, actor: Actor, content: str, filename: str = "") -> str:
        """Import one ``.ics`` for the sender, or for the member its name carries.

        A file named ``schedule<QQ number>.ics`` targets that member; importing
        for someone else needs a group chat and a manager, like editing.
        """
        target = _member_id_from_filename(filename) or actor.sender_id
        if denied := self.import_denied(actor, filename):
            return denied
        # Only the owner's own file may name the row after the sender; for
        # someone else the stored name, an @ mention or the QQ number is used.
        name = actor.sender_name if target == actor.sender_id else self._mention_name(actor, target)
        try:
            saved = await self._store_member_ics(
                actor.scope, target, content, name=name, source_file=filename, actor_id=actor.sender_id
            )
        except (UserError, ScheduleWriteConflict) as exc:
            return self.t("import.failed", reason=self._error(exc))
        return self.t(
            "import.saved",
            name=_clean(saved["name"]),
            id=target,
            count=saved["event_count"],
        )

    async def import_archive(self, actor: Actor, filename: str, data: bytes) -> str:
        """Import an exported ``.zip`` into the current chat (managers only)."""
        if denied := self.import_denied(actor, filename, archive=True):
            return denied
        try:
            archive = await asyncio.to_thread(_read_archive, data)
        except UserError as exc:
            return self.t("import.failed", reason=self._error(exc))
        scope = actor.scope
        existing = await self.store.get_scope_members(scope)
        imported: list[dict[str, Any]] = []
        skipped = [item.render(self.t) for item in archive["skipped"]]
        for member in archive["members"]:
            user_id = member["user_id"]
            try:
                if archive["format"] == EXPORT_FORMAT_BACKUP:
                    saved = await self._restore_backup_member(scope, member, actor_id=actor.sender_id)
                else:
                    saved = await self._store_member_ics(
                        scope,
                        user_id,
                        member["content"],
                        name=member.get("name", ""),
                        source_file=member.get("file") or filename,
                        actor_id=actor.sender_id,
                    )
            except (UserError, ScheduleWriteConflict) as exc:
                # One bad file must not abort the whole archive.
                skipped.append(self.t("import.skip.reason", file=member.get("file") or user_id, reason=self._error(exc)))
                continue
            saved["created"] = user_id not in existing
            imported.append(saved)

        override_count = 0
        if archive["format"] == EXPORT_FORMAT_BACKUP:
            override_count = await self._restore_day_overrides(
                scope,
                archive["day_overrides"],
                {member["user_id"] for member in archive["members"]},
                actor_id=actor.sender_id,
            )
        if not imported:
            return self.t("import.archiveEmpty") + (
                "\n" + self.t("import.skippedList", files=self._join(skipped[:5])) if skipped else ""
            )
        created = sum(1 for item in imported if item.get("created"))
        lines = [
            self.t(
                "import.archiveSaved",
                count=len(imported),
                created=created,
                updated=len(imported) - created,
                events=sum(int(item.get("event_count") or 0) for item in imported),
            )
        ]
        if archive["format"] == EXPORT_FORMAT_BACKUP:
            lines.append(self.t("import.markersRestored", count=override_count))
        if skipped:
            lines.append(self.t("import.skippedList", files=self._join(skipped[:10])))
        return "\n".join(lines)

    async def _restore_backup_member(
        self, scope: str, member: dict[str, Any], *, actor_id: str
    ) -> dict[str, Any]:
        """Write one member record from a backup archive back into the store."""
        user_id = str(member.get("user_id") or "")
        events = [item for item in member.get("events") or [] if isinstance(item, dict)]
        if len(events) > MAX_EVENTS_PER_FILE:
            raise UserError("ics.tooManyEvents", limit=MAX_EVENTS_PER_FILE)
        for event in events:
            check_rrule(str(event.get("RRULE") or ""), str(event.get("SUMMARY") or ""))
        previous = await self.store.get_member(scope, user_id)
        current = previous if isinstance(previous, dict) else {}
        source = member.get("info") if isinstance(member.get("info"), dict) else {}
        now = _now_iso()
        info = {
            key: value
            for key, value in source.items()
            if key
            not in {
                "name", "events", "event_count", "ics", "schedule", "updated_at",
                "schedule_updated_at", "last_modified_at", "last_modified_by",
                "_revision", "_day_overrides",
            }
        }
        base_ics = str(source.get("ics") or "")
        try:
            ics_text = await asyncio.to_thread(_serialize_schedule_ics, events, base_ics)
        except UserError:
            raise
        except Exception as exc:
            # A hand-edited backup can hold values icalendar refuses (a bad
            # RRULE, for example); skip that member instead of failing the import.
            raise UserError("ics.invalid") from exc
        info.update(
            {
                # The current name wins, so restoring a backup does not undo a
                # rename done after it was taken.
                "name": current.get("name") or _display_name(member.get("name") or "") or user_id,
                "event_count": len(events),
                "ics": ics_text,
                "updated_at": now,
                "schedule_updated_at": now,
                "last_modified_at": now,
                "last_modified_by": actor_id,
                "events": events,
            }
        )
        await self.store.put_member(scope, user_id, info)
        return {"user_id": user_id, "name": _display_name(info["name"]), "event_count": len(events)}

    async def _restore_day_overrides(
        self, scope: str, rows: list[dict[str, str]], member_ids: set[str], *, actor_id: str
    ) -> int:
        """Make one chat's markers match a backup for the members it contains."""
        now = _now_iso()
        prepared = [
            {
                "user_id": str(row.get("user_id") or ""),
                "day": str(row.get("day") or ""),
                "kind": str(row.get("kind") or ""),
                "source_day": str(row.get("source_day") or ""),
                "created_by": str(row.get("created_by") or "") or actor_id,
                "created_at": str(row.get("created_at") or "") or now,
            }
            for row in rows[:MAX_DAY_OVERRIDES_PER_SCOPE]
        ]
        return await self.store.replace_day_overrides(scope, set(member_ids) | {DAY_OVERRIDE_ALL}, prepared)

    # Export ---------------------------------------------------------------------

    async def export(self, actor: Actor, query: str) -> Export | str:
        """``/export_schedule [member|all] [ics|backup]``."""
        words = [word for word in str(query or "").split() if word]
        # "backup" only exists for the whole chat; "ics" is the default format
        # and alone still means the sender's own file.
        backup = any(word.lower() in {EXPORT_FORMAT_BACKUP, "备份"} for word in words)
        words = [w for w in words if w.lower() not in {EXPORT_FORMAT_ICS, EXPORT_FORMAT_BACKUP, "备份"}]
        archive_format = EXPORT_FORMAT_BACKUP if backup else EXPORT_FORMAT_ICS
        person = " ".join(words).lstrip("@")
        members = await self.members(actor)
        if not members:
            return self.t("schedule.noneInChat")
        if _is_all_query(person) or backup:
            if not actor.is_manager:
                return self.t("export.allNeedsManager")
            return await self._export_scope(actor.scope, members, archive_format)
        if not person and actor.mentions:
            person = actor.mentions[0][0]
        ids, error = self._member_ids(members, person, actor.sender_id)
        if error:
            return self._error(error)
        user_id = ids[0]
        info = members.get(user_id)
        if not isinstance(info, dict):
            return self.t("schedule.noneForYou") if user_id == actor.sender_id else self.t("member.notFound", name=person)
        name = _display_name(info.get("name") or user_id)
        content = await asyncio.to_thread(_member_ics_text, info, self.t("export.calendarName", name=name))
        filename = _member_ics_filename(user_id)
        payload = content.encode("utf-8")
        # Stored under a unique name so two chats exporting the same member at
        # once never send each other's file; the visible name stays the same.
        path = await asyncio.to_thread(write_export_file, self.paths, f"{uuid4().hex[:12]}-{filename}", payload)
        return Export(
            filename=filename,
            path=path,
            text=content if len(payload) <= 3500 else "",
            member_count=1,
            event_count=len(info.get("events") or []),
        )

    async def _export_scope(self, scope: str, members: dict[str, Any], archive_format: str) -> Export:
        now = self._now()
        if archive_format == EXPORT_FORMAT_BACKUP:
            overrides = await self.store.list_day_overrides(scope)
            content = await asyncio.to_thread(
                _build_backup_archive, scope, members, overrides, stamp=now, readme=self.t("export.backupReadme")
            )
        else:
            # Translated here, in the chat's context, not in the worker thread.
            by_name = {
                name: self.t("export.calendarName", name=name)
                for name in (
                    _display_name(info.get("name") or user_id)
                    for user_id, info in members.items()
                    if isinstance(info, dict)
                )
            }
            content = await asyncio.to_thread(
                _build_ics_bundle,
                scope,
                members,
                stamp=now,
                readme=self.t("export.icsReadme"),
                calendar_name=lambda name: by_name.get(name) or self.t("export.calendarName", name=name),
            )
        filename = f"course-schedule-{archive_format}-{_scope_slug(scope)}-{now:%Y%m%d-%H%M%S}.zip"
        path = await asyncio.to_thread(write_export_file, self.paths, f"{uuid4().hex[:12]}-{filename}", content)
        return Export(
            filename=filename,
            path=path,
            member_count=len(members),
            event_count=sum(len(info.get("events") or []) for info in members.values() if isinstance(info, dict)),
        )

    # Group members without a schedule ------------------------------------------

    async def missing_text(self, actor: Actor, group_members: list[dict[str, str]]) -> str:
        existing = await self.members(actor)
        missing = [member for member in group_members if member["user_id"] not in existing]
        if not missing:
            return self.t("missing.none", count=len(group_members))
        shown = [
            self.t("member.label", name=_clean(member["name"], 40), id=member["user_id"]) for member in missing[:50]
        ]
        lines = [self.t("missing.header", count=len(missing), total=len(group_members)), self._join(shown)]
        if len(missing) > len(shown):
            lines.append(self.t("missing.more", count=len(missing) - len(shown)))
        return "\n".join(lines)

    # Day view and rank board ----------------------------------------------------

    async def day_view(self, actor: Actor, query: str = "", *, offset: int = 0, render: bool = True) -> View:
        """The ``/classes`` picture (or text) for one day."""
        started_at = time.perf_counter()
        now = self._now()
        today = now.date()
        try:
            target = single_day_query(query, today) if query else None
        except UserError as exc:
            return View(self._error(exc) + "\n" + self.t("date.hint"))
        selected = target or today + timedelta(days=offset)
        members = await self.members(actor)
        if not members:
            return View(self.t("schedule.noneInChat"))
        all_rows = await asyncio.to_thread(daily_member_rows, members, selected, self.t, now=now)
        rows, folded = split_folded_rows(all_rows)
        weekday = self.t(f"weekday.{selected.isoweekday()}")
        title = self.t("day.title", date=f"{selected:%Y-%m-%d}", weekday=weekday)
        if selected == today:
            subtitle = self.t(
                "day.subtitleToday",
                total=len(all_rows),
                active=sum(row["status_key"] == "active" for row in rows),
                upcoming=sum(row["status_key"] == "upcoming" for row in rows),
            )
        else:
            subtitle = self.t(
                "day.subtitleOther",
                relative=relative_day_text(selected, today, self.t),
                total=len(all_rows),
                with_class=sum(1 for row in all_rows if row.get("course_count")),
            )
        folded_title = self.t(
            "day.foldedToday" if selected == today else "day.foldedOther",
            date=f"{selected:%m-%d}",
            count=len(folded),
        )
        footer = self.t(
            "render.footerArchive" if selected < today else "render.footerPlanned" if selected > today else "render.footerLive"
        )
        text = self._day_text(title, subtitle, rows, folded, folded_title)
        if not render:
            return View(text)
        present = {str(row.get("status_key") or "") for row in rows}
        legend = [
            (key, self.t(f"day.legend.{key}"))
            for key in ("active", "upcoming", "finished", "holiday")
            if key in present
        ]
        if any(row.get("override_note") for row in rows):
            legend.append(("scheduled", self.t("day.legend.shift")))
        path = await asyncio.to_thread(
            _draw_rows_image,
            title,
            rows,
            f"schedule_{selected:%Y%m%d}_{uuid4().hex[:10]}.jpg",
            self._render_context(),
            subtitle=subtitle,
            legend=legend,
            footer=footer,
            folded=folded,
            folded_title=folded_title,
            duration_label=self.t("day.durationLabel"),
            started_at=started_at,
        )
        return View(text, Path(path))

    def _day_text(
        self,
        title: str,
        subtitle: str,
        rows: list[dict[str, Any]],
        folded: list[dict[str, Any]],
        folded_title: str,
    ) -> str:
        lines = [title, subtitle]
        for row in rows:
            details = [_clean(row["course"], 80), str(row["time"])]
            if row.get("location"):
                details.append(_clean(row["location"], 60))
            details.append(f"{row['countdown_label']} {row['countdown']}")
            lines.append(
                self.t(
                    "day.textRow",
                    name=_clean(row["name"], 40),
                    status=row["status"],
                    details=" · ".join(details),
                )
            )
        if folded:
            lines.append(
                self.t("day.textFolded", title=folded_title, names=self._join([_clean(r["name"], 40) for r in folded]))
            )
        return "\n".join(lines)

    async def rank_view(self, actor: Actor, period: str = "", *, render: bool = True) -> View:
        started_at = time.perf_counter()
        members = await self.members(actor)
        if not members:
            return View(self.t("schedule.noneInChat"))
        now = self._now()
        raw = str(period or "").strip() or DEFAULT_RANK_PERIOD
        try:
            start, end, label = _parse_time_range(raw, now.date())
        except UserError:
            return View(self.t("rank.badRange"))
        if (end - start).days > RANK_MAX_RANGE_DAYS:
            return View(self.t("rank.rangeTooLong", limit=RANK_MAX_RANGE_DAYS))
        rows = await asyncio.to_thread(build_rank_rows, members, start, end, now=now)
        if not rows:
            return View(self.t("rank.noCourses"))
        top_n = self.settings().rank_top_n
        shown = rows[:top_n]
        total = _format_duration_minutes(sum(row["minutes"] for row in rows), self.t)
        title = self.t("rank.title")
        subtitle = self.t("rank.subtitle", range=label, count=len(rows), total=total)
        cards = [self._rank_card(row) for row in shown]
        lines = [title, subtitle]
        lines.extend(
            self.t(
                "rank.textRow",
                rank=row["rank"] or "-",
                name=_clean(row["name"], 40),
                hours=card["course"],
                detail=card["time"],
            )
            for row, card in zip(shown, cards, strict=True)
        )
        if len(rows) > top_n:
            lines.append(self.t("rank.topOnly", count=top_n))
        text = "\n".join(lines)
        if not render:
            return View(text)
        footer = self.t("rank.footer")
        if len(rows) > top_n:
            footer += " · " + self.t("rank.topOnly", count=top_n)
        path = await asyncio.to_thread(
            _draw_rows_image,
            title,
            cards,
            f"rank_{_scope_slug(label)}_{uuid4().hex[:10]}.jpg",
            self._render_context(),
            subtitle=subtitle,
            legend=[("none", self.t("rank.legendOverlap")), ("none", self.t("rank.legendAllDay"))],
            footer=footer,
            started_at=started_at,
        )
        return View(text, Path(path))

    def _rank_card(self, row: dict[str, Any]) -> dict[str, Any]:
        """Map one ranking row onto the shared member-card layout."""
        rank = int(row.get("rank") or 0)
        hours = _format_duration_minutes(int(row.get("minutes") or 0), self.t)
        elapsed = _format_duration_minutes(int(row.get("elapsed_minutes") or 0), self.t)
        return {
            "user_id": str(row.get("user_id") or ""),
            "name": str(row.get("name") or row.get("user_id") or ""),
            "status_key": rank_status_key(rank),
            "status": f"#{rank}" if rank else self.t("rank.noRank"),
            "course": hours,
            "time": self.t(
                "rank.counts",
                sessions=self.t("rank.sessions", count=int(row.get("course_count") or 0)),
                courses=self.t("rank.courses", count=int(row.get("course_names") or 0)),
            ),
            "duration": self.t("rank.elapsed", elapsed=elapsed, total=hours) if rank else self.t("rank.empty"),
            "progress": float(row.get("progress") or 0.0),
            "countdown_label": self.t("rank.share"),
            "countdown": f"{round(float(row.get('progress') or 0.0) * 100)}%" if rank else "—",
        }

    # Day markers ----------------------------------------------------------------

    async def _marker_targets(
        self, actor: Actor, person: str
    ) -> tuple[list[str], UserError | None, dict[str, Any]]:
        """Who a day-off / make-up-day command applies to.

        A manager in a group defaults to every member and may name or @ one
        member instead; everyone else can only mark themselves.
        """
        members = await self.members(actor)
        is_manager = actor.is_group and actor.is_manager
        query = _clean(person)
        if not query and actor.mentions:
            query = actor.mentions[0][0]
        if not query or _is_own_query(query):
            return ([DAY_OVERRIDE_ALL] if is_manager else [actor.sender_id]), None, members
        if not actor.is_group:
            return [], UserError("marker.privateSelfOnly"), members
        if _is_all_query(query):
            if is_manager:
                return [DAY_OVERRIDE_ALL], None, members
            return [], UserError("marker.allNeedsManager"), members
        ids, error = self._member_ids(members, query, actor.sender_id, allow_unknown_create=is_manager)
        if error and is_manager:
            mentioned, mention_error = self._mention_target(actor, query)
            if mentioned:
                ids, error = [mentioned], None
            elif mention_error:
                error = UserError("member.withHint", error=error, hint=mention_error)
        if error:
            return [], error, members
        if not ids:
            return [], UserError("marker.noTarget"), members
        target = ids[0]
        if target != actor.sender_id and not is_manager:
            return [], UserError("marker.othersNeedManager"), members
        return [target], None, members

    async def _existing_markers(self, scope: str) -> dict[str, dict[str, str]]:
        return {f"{row['user_id']}:{row['day']}": row for row in await self.store.list_day_overrides(scope)}

    async def set_marker(
        self,
        actor: Actor,
        kind: str,
        days: list[date],
        *,
        source_day: date | None = None,
        person: str = "",
    ) -> str:
        if not days:
            return self.t("marker.needDate")
        if len(days) > MAX_DAY_OVERRIDE_RANGE_DAYS:
            return self.t("date.rangeTooLong", limit=MAX_DAY_OVERRIDE_RANGE_DAYS)
        targets, error, members = await self._marker_targets(actor, person)
        if error:
            return self._error(error)
        if not targets:
            return self.t("marker.noTarget")
        if kind == DAY_OVERRIDE_SHIFT:
            if source_day is None:
                return self.t("marker.shiftNeedsSource")
            if source_day in set(days):
                return self.t("marker.shiftSameDay")
            if abs((source_day - days[0]).days) > MAX_DAY_OVERRIDE_SPAN_DAYS:
                return self.t("marker.shiftTooFar", limit=MAX_DAY_OVERRIDE_SPAN_DAYS)

        scope = actor.scope
        existing = await self._existing_markers(scope)
        keys = [f"{target}:{day.isoformat()}" for target in targets for day in days]
        added = len({key for key in keys if key not in existing})
        if len(existing) + added > MAX_DAY_OVERRIDES_PER_SCOPE:
            return self.t("marker.limit", limit=MAX_DAY_OVERRIDES_PER_SCOPE)

        source_text = source_day.isoformat() if source_day is not None and kind == DAY_OVERRIDE_SHIFT else ""
        now = _now_iso()
        for target in targets:
            for day in days:
                await self.store.set_day_override(
                    scope, target, day.isoformat(), kind,
                    source_day=source_text, created_by=actor.sender_id, created_at=now,
                )
        replaced = any(existing.get(key, {}).get("kind") not in (None, kind) for key in keys)
        label = self._join([self._member_label(members, target) for target in targets]) + day_count_text(days, self.t)
        day_text = format_day_list(days, self.t)
        if kind == DAY_OVERRIDE_SHIFT:
            reply = self.t("marker.shiftSet", days=day_text, who=label, source=f"{source_day:%Y-%m-%d}")
        else:
            reply = self.t("marker.holidaySet", days=day_text, who=label)
        notes: list[str] = []
        if replaced:
            notes.append(self.t("marker.noteReplaced"))
        if min(days) < self._now().date():
            notes.append(self.t("marker.notePast"))
        if notes:
            reply += self.t("common.parenthetical", text=self.t("common.clauseSeparator").join(notes))
        return reply

    async def clear_marker(self, actor: Actor, days: list[date], *, person: str = "") -> str:
        if not days:
            return self.t("marker.clearNeedDate")
        targets, error, members = await self._marker_targets(actor, person)
        if error:
            return self._error(error)
        if not targets:
            return self.t("marker.noTarget")
        scope = actor.scope
        existing = await self._existing_markers(scope)
        removed: list[date] = []
        kinds: set[str] = set()
        scope_wide: list[date] = []
        for target in targets:
            for day in days:
                row = existing.get(f"{target}:{day.isoformat()}")
                if row is None:
                    if target != DAY_OVERRIDE_ALL and f"{DAY_OVERRIDE_ALL}:{day.isoformat()}" in existing:
                        scope_wide.append(day)
                    continue
                if await self.store.delete_day_override(scope, target, day.isoformat()):
                    removed.append(day)
                    kinds.add(str(row["kind"]))
        if not removed and not scope_wide:
            return self.t("marker.nothingToClear", days=format_day_list(days, self.t))
        kind_key = "holiday" if kinds == {DAY_OVERRIDE_HOLIDAY} else "shift" if kinds == {DAY_OVERRIDE_SHIFT} else "any"
        label = self._join([self._member_label(members, target) for target in targets]) + day_count_text(
            removed or days, self.t
        )
        parts: list[str] = []
        if removed:
            parts.append(
                self.t("marker.cleared", days=format_day_list(removed, self.t), kind=self.t(f"marker.kind.{kind_key}"), who=label)
            )
        if scope_wide:
            parts.append(self.t("marker.scopeWide", days=format_day_list(scope_wide, self.t)))
        return self.t("common.sentenceSeparator").join(parts)

    async def list_markers(self, actor: Actor) -> str:
        rows = await self.store.list_day_overrides(actor.scope)
        if not rows:
            return self.t("marker.listEmpty")
        members = await self.members(actor)
        today = self._now().date()
        shown = rows[:50]
        lines = [self.t("marker.listHeader", count=len(rows))]
        for row in shown:
            day = date.fromisoformat(row["day"])
            day_text = f"{day:%Y-%m-%d}" + (self.t("marker.pastSuffix") if day < today else "")
            label = self._member_label(members, row["user_id"])
            if row["kind"] == DAY_OVERRIDE_SHIFT and row["source_day"]:
                source = date.fromisoformat(row["source_day"])
                lines.append(self.t("marker.listShift", day=day_text, source=f"{source:%Y-%m-%d}", who=label))
            else:
                lines.append(self.t("marker.listHoliday", day=day_text, who=label))
        if len(rows) > len(shown):
            lines.append(self.t("marker.listMore", count=len(rows), shown=len(shown)))
        lines.append(self.t("marker.listFooter"))
        return "\n".join(lines)

    async def marker_command(self, actor: Actor, tail: str, kind: str) -> str:
        """Parse a /day_off or /swap_day tail and apply the marker."""
        today = self._now().date()
        try:
            days, rest = split_day_override_args(tail, today, ranges=kind != DAY_OVERRIDE_SHIFT)
        except UserError as exc:
            return self._error(exc)
        person = " ".join(rest)
        if not days:
            return self.t("marker.usageShift" if kind == DAY_OVERRIDE_SHIFT else "marker.usageHoliday")
        if kind == DAY_OVERRIDE_SHIFT:
            if len(days) < 2:
                return self.t("marker.shiftNeedsSource")
            if len(days) > 2:
                return self.t("marker.shiftTwoDates")
            return await self.set_marker(actor, kind, days[:1], source_day=days[1], person=person)
        return await self.set_marker(actor, kind, days, person=person)

    async def clear_command(self, actor: Actor, tail: str) -> str:
        today = self._now().date()
        try:
            days, rest = split_day_override_args(tail, today)
        except UserError as exc:
            return self._error(exc)
        if not days:
            return self.t("marker.usageClear")
        return await self.clear_marker(actor, days, person=" ".join(rest))

    # course_find ----------------------------------------------------------------

    @staticmethod
    def _time_range(value: str, now: datetime) -> tuple[datetime, datetime, str] | None:
        """Parse find's optional range; None means all stored event definitions."""
        raw = str(value or "").strip()
        if not raw or raw.lower() in _ALL_RANGE_WORDS:
            return None
        try:
            parsed = _parse_time_range(raw, now.date())
        except UserError as exc:
            day_error = exc
        else:
            if (parsed[1] - parsed[0]).days > MAX_FIND_RANGE_DAYS:
                raise UserError("find.rangeTooLong", limit=MAX_FIND_RANGE_DAYS)
            return parsed
        # Not a day range: accept a full date-time range such as
        # 2026-09-01 08:00..2026-09-01 10:00.
        parts = [
            part.strip()
            for part in re.split(r"\s*(?:\.\.|~|至|到|—|\bto\b)\s*", raw, maxsplit=1, flags=re.IGNORECASE)
            if part.strip()
        ]
        try:
            if len(parts) == 1:
                start = datetime.fromisoformat(parts[0].replace("Z", "+00:00"))
                end = start + timedelta(minutes=1)
            elif len(parts) == 2:
                start = datetime.fromisoformat(parts[0].replace("Z", "+00:00"))
                end = datetime.fromisoformat(parts[1].replace("Z", "+00:00"))
            else:
                raise ValueError(raw)
        except ValueError as exc:
            raise UserError("find.badRange") from (day_error or exc)
        start = (start if start.tzinfo else start.replace(tzinfo=LOCAL_TZ)).astimezone(LOCAL_TZ)
        end = (end if end.tzinfo else end.replace(tzinfo=LOCAL_TZ)).astimezone(LOCAL_TZ)
        if end <= start:
            raise UserError("find.rangeReversed")
        if (end - start).days > MAX_FIND_RANGE_DAYS:
            raise UserError("find.rangeTooLong", limit=MAX_FIND_RANGE_DAYS)
        return start, end, f"{start:%Y-%m-%d %H:%M}..{end:%Y-%m-%d %H:%M}"

    @staticmethod
    def _status(start: datetime, end: datetime, now: datetime) -> str:
        if start <= now < end:
            return "current"
        return "future" if start > now else "past"

    async def find(
        self, actor: Actor, person: str = "", time_range: str = "", field_name: str = "", value: str = ""
    ) -> str:
        members = await self.members(actor)
        if not members:
            return self.t("schedule.noneInChat")
        raw_field = str(field_name or "").strip()
        raw_value = str(value or "").strip()
        if not raw_value and (":" in raw_field or "=" in raw_field):
            separator = ":" if ":" in raw_field else "="
            raw_field, raw_value = (part.strip() for part in raw_field.split(separator, 1))
        field = _FIELDS.get(raw_field.lower().replace(" ", ""), "")
        if raw_field and raw_field.lower() not in _ALL_RANGE_WORDS and not field:
            return self.t("find.badField")
        if field and not raw_value:
            return self.t("find.valueRequired")
        if raw_value and not field:
            return self.t("find.fieldRequired")

        ids, error = self._member_ids(members, person, actor.sender_id, allow_all=True)
        if error:
            return self._error(error)
        ids = [user_id for user_id in ids if user_id in members]
        if person and not ids:
            return self.t("schedule.noneForYou") if _is_own_query(person) else self.t("member.notFound", name=_clean(person))
        if not ids:
            return self.t("schedule.noneForYou")

        now = self._now()
        try:
            parsed = self._time_range(time_range, now)
            if not parsed and field == "date":
                try:
                    date.fromisoformat(raw_value)
                except ValueError:
                    return self.t("find.badDateValue")
                parsed = self._time_range(raw_value, now)
        except UserError as exc:
            return self._error(exc)
        start_bound = end_bound = None
        range_label = self.t("find.allEvents")
        if parsed:
            start_bound, end_bound, range_label = parsed

        wanted = _clean(raw_value).casefold()
        weekday = _WEEKDAY_ALIASES.get(raw_value.lower()) if field == "weekday" else None
        if field == "weekday" and weekday is None:
            return self.t("find.badWeekday")
        duration = 0
        if field == "duration":
            try:
                duration = int(raw_value)
            except ValueError:
                return self.t("find.badDuration")
        status_value = _STATUS_ALIASES.get(wanted, wanted) if field == "status" else ""

        rows = await asyncio.to_thread(
            self._find_rows, members, ids, start_bound, end_bound, now,
            field, raw_value, wanted, weekday, duration, status_value,
        )
        summaries = [
            self.t(
                "find.memberSummary",
                who=self._member_label(members, user_id),
                count=len([e for e in members[user_id].get("events", []) if isinstance(e, dict)]),
            )
            for user_id in ids
            if isinstance(members.get(user_id), dict)
        ]
        lines = [self.t("find.dataNotice"), self.t("find.range", range=range_label)]
        if _is_all_query(person) or (not person and not field and not parsed):
            lines.append(self.t("find.memberHeader", count=len(summaries)))
            lines.extend(f"- {summary}" for summary in summaries)
        if not rows:
            lines.append(self.t("find.noMatch"))
            return "\n".join(lines)
        shown = rows[:_FIND_MAX_ROWS]
        lines.append(
            self.t("find.resultHeaderClipped", count=len(rows), shown=_FIND_MAX_ROWS)
            if len(rows) > _FIND_MAX_ROWS
            else self.t("find.resultHeader", count=len(rows))
        )
        for row in shown:
            details = [
                f"course_id={row['course_id']}",
                f"{row['start']:%Y-%m-%d %H:%M}-{row['end']:%H:%M}",
                row["course"],
                f"status={row['status']}",
                self.t("find.duration", minutes=row["duration"]),
            ]
            if row["shifted_from"]:
                details.append(self.t("find.shiftedFrom", day=row["shifted_from"]))
            if row["location"]:
                details.append(self.t("find.location", value=row["location"]))
            if row["description"]:
                details.append(self.t("find.description", value=row["description"]))
            if row["rrule"]:
                details.append(self.t("find.rrule", value=row["rrule"]))
            lines.append(f"- {self.t('member.label', name=row['member'], id=row['user_id'])} | " + " | ".join(details))
        if len(rows) > _FIND_MAX_ROWS:
            lines.append(self.t("find.narrow", limit=_FIND_MAX_ROWS))
        return "\n".join(lines)

    def _find_rows(
        self,
        members: dict[str, Any],
        ids: list[str],
        start_bound: datetime | None,
        end_bound: datetime | None,
        now: datetime,
        field: str,
        raw_value: str,
        wanted: str,
        weekday: int | None,
        duration: int,
        status_value: str,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        untitled = self.t("course.untitled")
        for user_id in ids:
            info = members.get(user_id)
            if not isinstance(info, dict):
                continue
            member_name = _clean(info.get("name") or user_id, 60)
            events = [item for item in info.get("events", []) if isinstance(item, dict)]
            occurrences: list[tuple[int, dict[str, Any]]] = []
            if start_bound is None or end_bound is None:
                for index, event in enumerate(events, 1):
                    start, end = _event_datetimes(event)
                    if start and end:
                        occurrences.append((index, {**event, "_start": start, "_end": end}))
            else:
                occurrences = _expand_indexed_occurrences(
                    events, _member_day_overrides(info), start_bound, end_bound
                )
            source_file = _clean(info.get("source_file")).casefold()
            for course_id, occurrence in occurrences:
                start, end = occurrence["_start"], occurrence["_end"]
                course = _clean(occurrence.get("SUMMARY"), MAX_COURSE_CHARS) or untitled
                location = _clean(occurrence.get("LOCATION"), MAX_LOCATION_CHARS)
                description = _clean(occurrence.get("DESCRIPTION"), 300)
                rrule = _clean(occurrence.get("RRULE"), MAX_RRULE_CHARS)
                status = self._status(start, end, now)
                minutes = max(1, round((end - start).total_seconds() / 60))
                if field and not self._row_matches(
                    field, raw_value, wanted, weekday, duration, status_value,
                    course=course, location=location, description=description, rrule=rrule,
                    member=member_name, user_id=user_id, source_file=source_file,
                    status=status, start=start, end=end, minutes=minutes,
                ):
                    continue
                rows.append(
                    {
                        "course_id": course_id, "user_id": user_id, "member": member_name,
                        "course": course, "location": location, "description": description,
                        "start": start, "end": end, "duration": minutes, "status": status,
                        "rrule": rrule, "shifted_from": _clean(occurrence.get("_shifted_from")),
                    }
                )
        rows.sort(key=lambda row: (row["start"], row["member"].casefold(), row["user_id"], row["course_id"]))
        return rows

    @staticmethod
    def _row_matches(field: str, raw_value: str, wanted: str, weekday: int | None, duration: int,
                     status_value: str, **row: Any) -> bool:
        if field in {"course", "location", "description", "rrule"}:
            return wanted in str(row[field]).casefold()
        if field == "member":
            return str(row["member"]).casefold() == wanted
        if field == "source_file":
            return wanted in row["source_file"]
        if field == "user_id":
            return row["user_id"] == raw_value
        if field == "status":
            return row["status"] == status_value
        if field == "date":
            return f"{row['start']:%Y-%m-%d}" == raw_value
        if field == "weekday":
            return row["start"].isoweekday() == weekday
        if field == "duration":
            return row["minutes"] == duration
        if field == "start_time":
            return f"{row['start']:%Y-%m-%d %H:%M}" == raw_value
        if field == "end_time":
            return f"{row['end']:%Y-%m-%d %H:%M}" == raw_value
        return True

    # course_edit ----------------------------------------------------------------

    async def edit(
        self,
        actor: Actor,
        action: str,
        *,
        person: str = "",
        course_id: int = 0,
        course: str = "",
        start_time: str = "",
        end_time: str = "",
        location: str = "",
        description: str = "",
        rrule: str = "",
        member_name: str = "",
        clear_fields: str = "",
    ) -> str:
        operation = _ACTIONS.get(str(action or "").strip().lower(), "")
        if not operation:
            return self.t("edit.badAction")
        members = await self.members(actor)
        target, error = self._resolve_person(actor, members, person, create=operation == "create")
        if error:
            return self._error(error)
        if not target:
            return self.t("edit.noTarget")
        if target != actor.sender_id and not (actor.is_group and actor.is_manager):
            return self.t("edit.othersNeedManager" if actor.is_group else "edit.privateSelfOnly")

        info = members.get(target)
        if operation != "create" and not isinstance(info, dict):
            return self.t("member.notFound", name=_clean(person) or target)
        if not isinstance(info, dict):
            info = {
                "name": _clean(member_name)
                or self._mention_name(actor, target)
                or (_clean(actor.sender_name) if target == actor.sender_id else "")
                or target,
                "events": [],
                "ics": "",
                "source": "manual",
            }
        new_name = _clean(member_name, 10_000)
        if new_name:
            if len(new_name) > MAX_NAME_CHARS:
                return self.t("edit.nameTooLong", limit=MAX_NAME_CHARS)
            info = dict(info)
            info["name"] = new_name

        clear: set[str] = set()
        for item in re.split(r"[,，、\s]+", str(clear_fields or "")):
            if not item:
                continue
            name = _FIELDS.get(item.lower(), "")
            if name not in {"location", "description", "rrule"}:
                return self.t("edit.badClearField", field=_clean(item, 40))
            clear.add(name)
        if (
            len(str(course or "")) > MAX_COURSE_CHARS
            or len(str(location or "")) > MAX_LOCATION_CHARS
            or len(str(description or "")) > MAX_DESCRIPTION_CHARS
            or len(str(rrule or "")) > MAX_RRULE_CHARS
        ):
            return self.t("edit.tooLong")

        label = self.t("member.label", name=_clean(info.get("name") or target), id=target)
        events = [dict(item) for item in info.get("events", []) if isinstance(item, dict)]
        try:
            if operation == "create":
                course_text = _clean(course, MAX_COURSE_CHARS)
                if not course_text or not str(start_time or "").strip() or not str(end_time or "").strip():
                    return self.t("edit.createNeedsFields")
                if len(events) >= MAX_EVENTS_PER_FILE:
                    return self.t("edit.tooManyEvents", limit=MAX_EVENTS_PER_FILE)
                events.append(
                    make_event(
                        course_text, start_time, end_time,
                        location=_clean(location, MAX_LOCATION_CHARS),
                        description=str(description or "").strip(),
                        rrule=str(rrule or "").strip(),
                    )
                )
                await self._save_events(actor, target, info, events)
                return self.t("edit.created", who=label, course=course_text, count=len(events))

            try:
                index = int(course_id) - 1
            except (TypeError, ValueError):
                index = -1
            if operation == "delete":
                if index < 0 or index >= len(events):
                    return self.t("edit.badCourseId", count=len(events))
                removed = events.pop(index)
                await self._save_events(actor, target, info, events)
                return self.t(
                    "edit.deleted",
                    who=label,
                    course=_clean(removed.get("SUMMARY")) or str(course_id),
                    count=len(events),
                )
            if index < 0:
                if not new_name:
                    return self.t("edit.updateNeedsCourseId")
                await self._save_events(actor, target, info, events)
                return self.t("edit.renamed", who=label)
            if index >= len(events):
                return self.t("edit.badCourseId", count=len(events))
            old = events[index]
            updated = make_event(
                _clean(course, MAX_COURSE_CHARS) or str(old.get("SUMMARY") or ""),
                str(start_time or "").strip() or str(old.get("DTSTART") or ""),
                str(end_time or "").strip() or str(old.get("DTEND") or ""),
                location="" if "location" in clear else (_clean(location, MAX_LOCATION_CHARS) or str(old.get("LOCATION") or "")),
                description="" if "description" in clear else (str(description or "").strip() or str(old.get("DESCRIPTION") or "")),
                rrule="" if "rrule" in clear else (str(rrule or "").strip() or str(old.get("RRULE") or "")),
                uid=str(old.get("UID") or ""),
            )
            if old.get("RAW_ICAL"):
                updated["RAW_ICAL"] = str(old["RAW_ICAL"])
            events[index] = updated
            await self._save_events(actor, target, info, events)
            return self.t("edit.updated", who=label, id=course_id, count=len(events))
        except (UserError, ScheduleWriteConflict) as exc:
            return self._error(exc)

    async def _save_events(
        self, actor: Actor, target: str, info: dict[str, Any], events: list[dict[str, str]]
    ) -> None:
        # End time breaks ties so two classes starting together keep one order;
        # course_id is a position, so every writer sorts the same way.
        events.sort(key=lambda item: (item.get("DTSTART", ""), item.get("DTEND", "")))
        now = _now_iso()
        updated = {key: value for key, value in info.items() if key != "schedule"}
        updated["name"] = updated.get("name") or target
        updated["events"] = events
        updated["event_count"] = len(events)
        try:
            updated["ics"] = await asyncio.to_thread(_serialize_schedule_ics, events, str(info.get("ics") or ""))
        except UserError:
            raise
        except Exception as exc:
            raise UserError("ics.invalid") from exc
        updated["source"] = "ics"
        updated["updated_at"] = now
        updated["schedule_updated_at"] = now
        updated["last_modified_by"] = actor.sender_id
        await self.store.put_member(
            actor.scope, target, updated, expected_revision=int(info.get("_revision") or 0)
        )


__all__ = ["Actor", "CourseScheduleService", "Export", "View"]
