"""Both languages: catalogs agree, every key the code uses exists, and English output has no Chinese.

The English run uses ASCII-only user data, so any CJK character in a reply,
tool result or drawn picture label is interface text that missed the catalog.
"""

from __future__ import annotations

import ast
import asyncio
import re
import string
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from _plugin_loader import ROOT, Context, MessageEvent, PluginSettings, ToolContext, catalog, load_plugin_module

PACKAGE = "course_schedule_i18n_test_plugin"
main = load_plugin_module(PACKAGE, "main")
service_module = load_plugin_module(PACKAGE, "service")
constants = load_plugin_module(PACKAGE, "constants")

CJK = re.compile(r"[　-〿㐀-鿿＀-￯]")
PLURAL = re.compile(r"_(one|other)$")


def base_keys(entries: dict[str, str]) -> dict[str, set[str]]:
    """key -> placeholders, with plural variants folded into their base key."""
    result: dict[str, set[str]] = {}
    for key, text in entries.items():
        names = {name for _, name, _, _ in string.Formatter().parse(text) if name}
        result.setdefault(PLURAL.sub("", key), set()).update(names)
    return result


ZH = base_keys(catalog("zh-CN"))
EN = base_keys(catalog("en"))
NAMESPACES = {key.split(".", 1)[0] for key in ZH}
KEY_SHAPE = re.compile(r"^[a-z]+(\.[A-Za-z0-9]+)+$")
FILE_NAME = re.compile(r"\.(ics|zip|json|txt|bin|jpg|png)$")


def code_keys() -> set[str]:
    """Every string literal in the code shaped like a key of a catalog namespace."""
    found: set[str] = set()
    for path in [ROOT / "main.py", *sorted((ROOT / "plugin").glob("*.py"))]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and KEY_SHAPE.match(node.value)
                and node.value.split(".", 1)[0] in NAMESPACES
                and not FILE_NAME.search(node.value)
            ):
                found.add(node.value)
    return found


# Keys built with f-strings, listed with every value the code can produce.
DYNAMIC = {
    *(f"day.legend.{key}" for key in ("active", "upcoming", "finished", "holiday")),
    *(f"store.conflict.{kind}" for kind in ("created", "updated")),
    *(f"weekday.{number}" for number in range(1, 8)),
    *(f"date.relative.{key}" for key in ("today", "tomorrow", "dayAfterTomorrow", "inThreeDays", "yesterday", "dayBeforeYesterday")),
    *(f"marker.kind.{kind}" for kind in ("holiday", "shift", "any")),
}


class CatalogTests(unittest.TestCase):
    def test_both_catalogs_have_the_same_keys_and_placeholders(self) -> None:
        self.assertEqual(sorted(set(ZH) ^ set(EN)), [])
        for key in ZH:
            self.assertEqual(ZH[key], EN[key], key)

    def test_every_key_the_code_uses_exists(self) -> None:
        used = code_keys() | DYNAMIC
        missing = sorted(key for key in used if key not in ZH)
        self.assertEqual(missing, [])
        # The scan must actually see the code's keys, not pass vacuously.
        self.assertGreater(len(used), 200)

    def test_no_unused_keys(self) -> None:
        used = code_keys() | DYNAMIC
        self.assertEqual(sorted(set(ZH) - used), [])

    def test_english_catalog_has_no_chinese(self) -> None:
        for key, text in catalog("en").items():
            self.assertIsNone(CJK.search(text), key)


ICS_TEMPLATE = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nSUMMARY:{summary}\r\nLOCATION:Room 1\r\n"
    "DTSTART;TZID=Asia/Shanghai:{start}\r\nDTEND;TZID=Asia/Shanghai:{end}\r\nRRULE:FREQ=DAILY;COUNT=30\r\n"
    "END:VEVENT\r\nEND:VCALENDAR\r\n"
)


class ImageEvent(MessageEvent):
    """A host with image and file replies, so pictures are really drawn."""

    def image_result(self, path):
        return self.plain_result(f"[image {Path(path).name}]")

    def file_result(self, path, name):
        return self.plain_result(f"[file {name}]")


class LanguageRunTests(unittest.TestCase):
    """Drive the plugin like a chat would, in one language, and collect every text."""

    def run_chat(self, locale: str) -> tuple[list[str], list[str]]:
        replies: list[str] = []
        drawn: list[str] = []
        real_draw = service_module._draw_rows_image

        def capture(title, rows, filename, context, **kwargs):
            drawn.extend([title, kwargs["subtitle"], kwargs["footer"], kwargs.get("folded_title", ""),
                          kwargs.get("duration_label", ""), context.unknown_member, context.empty_text, context.elapsed])
            drawn.extend(label for _key, label in kwargs["legend"])
            for row in [*rows, *(kwargs.get("folded") or [])]:
                drawn.extend(str(row.get(field, "")) for field in ("status", "time", "duration", "countdown_label", "countdown", "course"))
            return real_draw(title, rows, filename, context, **kwargs)

        async def scenario() -> None:
            service_module._draw_rows_image = capture
            temp = tempfile.mkdtemp()
            plugin = main.CourseSchedulePlugin(Context(Path(temp), locale), PluginSettings({"fetch_avatars": False}))
            plugin.service.clock = lambda: datetime(2026, 9, 16, 9, 30, tzinfo=constants.LOCAL_TZ)

            def event(text: str, sender: str = "100", *, role: str = "member", owner: bool = False, group: bool = True, segments=None):
                return ImageEvent(
                    session="group:qq:1" if group else f"private:qq:{sender}", text=text, sender_id=sender,
                    sender_name={"100": "Alice", "200": "Bob", "300": "Carol"}.get(sender, sender),
                    adapter="qq", group_id="1" if group else "", channel_ref="group:qq:1" if group else f"private:qq:{sender}",
                    is_owner=owner, segments=segments or [], raw={"self_id": "999", "sender": {"role": role}},
                )

            async def say(method, text: str, **kwargs):
                replies.extend([result.text async for result in getattr(plugin, method)(event(text, **kwargs))])

            for sender, summary, start, end in (
                ("100", "Calculus", "20260901T090000", "20260901T103000"),
                ("200", "Physics", "20260901T140000", "20260901T153000"),
                ("300", "History", "20260901T070000", "20260901T080000"),
            ):
                await say("import_schedule", "/import_schedule " + ICS_TEMPLATE.format(uid=sender, summary=summary, start=start, end=end), sender=sender)
            await say("import_schedule", "/import_schedule", sender="100")
            await say("import_schedule", "/import_schedule BEGIN:VCALENDAR\r\nEND:VCALENDAR", sender="100")
            for text in ("/classes", "/classes tomorrow", "/classes Sep 1", "/classes Feb 30", "/classes someday", "/classes Sep 1 to Sep 3"):
                await say("classes", text)
            await say("classes_today", "/classes_today")
            await say("classes_tomorrow", "/classes_tomorrow")
            for text in ("/class_rank", "/class_rank last week", "/class_rank whenever", "/class_rank 2020-01-01..2030-01-01", "/class_rank 2020-01-01..2020-01-02"):
                await say("class_rank", text)
            await say("day_off", "/day_off", sender="200")
            await say("day_off", "/day_off Sep 17", sender="200")
            await say("day_off", "/day_off Sep 18 Alice", sender="200")
            await say("day_off", "/day_off Sep 18 all", sender="200")
            await say("day_off", "/day_off Sep 20 to Sep 22", sender="100", role="admin")
            await say("day_off", "/day_off Sep 15", sender="100", role="admin")
            await say("day_off", "/day_off Sep 19 Nobody", sender="100", role="admin")
            await say("day_off", "/day_off Sep 19 Bob", sender="200", group=False)
            await say("swap_day", "/swap_day Sep 26 Sep 18", sender="100", role="admin")
            await say("swap_day", "/swap_day Sep 26", sender="100", role="admin")
            await say("swap_day", "/swap_day Sep 26 Sep 26", sender="100", role="admin")
            await say("swap_day", "/swap_day Sep 26 Sep 25 Sep 24", sender="100", role="admin")
            await say("swap_day", "/swap_day", sender="100", role="admin")
            await say("swap_day", "/swap_day Sep 26 Sep 1 2030", sender="100", role="admin")
            await say("swap_day", "/swap_day Sep 27 Sep 18 Bob", sender="100", role="admin")
            await say("classes", "/classes Sep 26")
            await say("classes", "/classes Sep 20")
            await say("days_off", "/days_off")
            await say("clear_day", "/clear_day Sep 20", sender="200")
            await say("clear_day", "/clear_day Sep 17", sender="200")
            await say("clear_day", "/clear_day Sep 25", sender="200")
            await say("clear_day", "/clear_day", sender="200")
            await say("clear_day", "/clear_day Sep 20 to Sep 22", sender="100", role="admin")
            await say("export_schedule", "/export_schedule")
            await say("export_schedule", "/export_schedule all", sender="200")
            await say("export_schedule", "/export_schedule all backup", sender="100", role="owner")
            await say("export_schedule", "/export_schedule Nobody")
            await say("missing_schedules", "/missing_schedules", group=False)
            await say("missing_schedules", "/missing_schedules")
            await say("import_schedule", "/import_schedule", segments=[{"type": "file", "data": {"name": "a.zip", "file_id": "z"}}])

            ctx = ToolContext(session="group:qq:1", actor="100", group=True)
            calls = [
                {},
                {"person": "all"},
                {"time_range": "this week"},
                {"time_range": "Sep 1 08:00..Sep 1 09:00"},
                {"time_range": "2026-09-01 08:00..2026-09-01 12:00"},
                {"field": "status", "value": "past"},
                {"field": "weekday", "value": "funday"},
                {"field": "duration", "value": "long"},
                {"field": "date", "value": "Sep 1"},
                {"field": "color", "value": "red"},
                {"field": "course"},
                {"value": "x"},
                {"person": "Nobody"},
                {"time_range": "2026-09-02 10:00..2026-09-02 09:00"},
                {"time_range": "Sep 26", "person": "Alice"},
            ]
            replies.extend([await plugin.course_find(ctx, **arguments) for arguments in calls])
            edits = [
                ("explode", {}),
                ("create", {"course": "Art"}),
                ("create", {"course": "Art", "start_time": "2026-09-02 10:00", "end_time": "2026-09-02 09:00"}),
                ("create", {"course": "Art", "start_time": "noon", "end_time": "later"}),
                ("create", {"course": "Art", "start_time": "2026-09-02 10:00", "end_time": "2026-09-02 11:00", "rrule": "BYDAY=MO"}),
                ("create", {"course": "Art", "start_time": "2026-09-02 10:00", "end_time": "2026-09-02 11:00", "rrule": "nonsense;;"}),
                ("create", {"course": "Art", "start_time": "2026-09-02 10:00", "end_time": "2026-09-02 11:00"}),
                ("update", {"course_id": 99}),
                ("update", {}),
                ("update", {"member_name": "Alice A"}),
                ("update", {"course_id": 1, "location": "Lab", "clear_fields": "description"}),
                ("update", {"course_id": 1, "clear_fields": "course"}),
                ("update", {"course_id": 1, "course": "x" * 300}),
                ("update", {"person": "Bob", "course_id": 1, "course": "Hacked"}),
                ("delete", {"course_id": 2}),
                ("create", {"person": "Nobody", "course": "Art", "start_time": "2026-09-02 10:00", "end_time": "2026-09-02 11:00"}),
            ]
            for action, arguments in edits:
                replies.append(await plugin.course_edit(ctx, action, **arguments))
            private = ToolContext(session="private:qq:100", actor="100")
            replies.append(await plugin.course_edit(private, "update", person="200", course_id=1))
            await plugin.terminate()

        try:
            asyncio.run(scenario())
        finally:
            service_module._draw_rows_image = real_draw
        return replies, drawn

    def test_english_output_has_no_chinese_and_no_raw_keys(self) -> None:
        replies, drawn = self.run_chat("en")
        self.assertIn("Classes · Wednesday 2026-09-16", drawn)
        self.assertIn("Saved the schedule of Alice (100): 1 event.", replies)
        self.assertGreaterEqual(len(replies), 80)
        self.assertGreater(len(drawn), 100)
        for text in [*replies, *drawn]:
            self.assertIsNone(CJK.search(text), text)
            for word in re.findall(r"[a-z]+(?:\.[A-Za-z0-9]+)+", text):
                self.assertNotIn(word, ZH, f"raw key {word!r} in {text!r}")

    def test_chinese_output_has_no_raw_keys(self) -> None:
        replies, drawn = self.run_chat("zh-CN")
        for text in [*replies, *drawn]:
            for word in re.findall(r"[a-z]+(?:\.[A-Za-z0-9]+)+", text):
                self.assertNotIn(word, ZH, f"raw key {word!r} in {text!r}")
        joined = "\n".join(replies)
        # Spot checks that the Chinese run really is Chinese.
        self.assertIn("已保存 Alice(100) 的课程表", joined)
        self.assertIn("课程表 · 2026-09-16 周三", drawn)
        self.assertIn("导入压缩包需要管理员（群主、群管理员或机器人主人）。", joined)


class ToolDescriptionTests(unittest.TestCase):
    def test_tool_descriptions_are_english_and_name_their_risks(self) -> None:
        api = __import__("shiritaibot.api", fromlist=["hook"])
        tools = {name: options for kind, name, options in api.hook.registry if kind == "llm_tool"}
        self.assertEqual(tools["course_find"]["name"], "course_find")
        self.assertEqual(tools["course_find"]["risk"], "safe")
        self.assertTrue(tools["course_find"]["read_only"])
        self.assertEqual(tools["course_edit"]["risk"], "normal")
        for name in ("course_find", "course_edit"):
            self.assertTrue(tools[name]["chat"])
            doc = getattr(main.CourseSchedulePlugin, name).__doc__
            self.assertIsNone(CJK.search(doc), name)


if __name__ == "__main__":
    unittest.main()
