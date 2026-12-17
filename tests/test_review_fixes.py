"""Regression tests for the findings of the code review of the port."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta

import httpx
from _plugin_loader import load_plugin_module
from _service import ServiceCase
from test_main import CDN, ICS, PluginCase

PACKAGE = "course_schedule_review_fixes_test_plugin"
domain = load_plugin_module(PACKAGE, "domain")
occurrences = load_plugin_module(PACKAGE, "occurrences")
errors = load_plugin_module(PACKAGE, "errors")
constants = load_plugin_module(PACKAGE, "constants")


def calendar(rule: str, summary: str = "Math") -> str:
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:r1\r\n"
        f"SUMMARY:{summary}\r\nDTSTART;TZID=Asia/Shanghai:20260901T090000\r\n"
        f"DTEND;TZID=Asia/Shanghai:20260901T100000\r\nRRULE:{rule}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )


class ListenerDoesNotBlockTests(PluginCase):
    """Finding 1: the adapter handles events one at a time, so the listener must return fast."""

    def slow_client(self, seconds: float) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(seconds)
            return httpx.Response(200, content=ICS.encode())

        self.plugin.qq._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def test_the_listener_returns_before_the_download_finishes(self) -> None:
        self.slow_client(0.5)
        event = self.event(segments=[{"type": "file", "data": {"name": "a.ics", "url": CDN}}])

        async def go() -> float:
            started = time.perf_counter()
            await self.plugin.on_message(event)
            elapsed = time.perf_counter() - started
            self.assertTrue(event.is_stopped)
            self.assertEqual(event.sent, [])
            await asyncio.gather(*list(self.plugin._tasks))
            return elapsed

        self.assertLess(asyncio.run(go()), 0.2)
        self.assertEqual(event.sent, ["Saved the schedule of user100 (100): 1 event."])

    def test_terminate_cancels_a_running_import(self) -> None:
        self.slow_client(30)
        event = self.event(segments=[{"type": "file", "data": {"name": "a.ics", "url": CDN}}])

        async def go() -> None:
            await self.plugin.on_message(event)
            self.assertEqual(len(self.plugin._tasks), 1)
            await self.plugin.terminate()
            self.assertEqual(self.plugin._tasks, set())

        asyncio.run(asyncio.wait_for(go(), 5))
        self.assertEqual(event.sent, [])

    def test_a_member_file_for_someone_else_is_refused_before_downloading(self) -> None:
        event = self.event(segments=[{"type": "file", "data": {"name": "schedule200.ics", "url": CDN}}])
        self.listen(event)
        self.assertIn("needs a manager", event.sent[0])
        self.assertEqual(self.fetched, [])


class RecurrenceLimitTests(ServiceCase):
    """Finding 2: rules finer than daily are refused, and expansion is capped."""

    package = PACKAGE

    def test_edit_and_import_refuse_rules_finer_than_daily(self) -> None:
        for frequency in ("SECONDLY", "MINUTELY", "HOURLY"):
            with self.assertRaises(errors.UserError) as caught:
                domain.make_event("Math", "2026-09-01 09:00", "2026-09-01 10:00", rrule=f"FREQ={frequency}")
            self.assertEqual(caught.exception.key, "ics.ruleTooFrequent")
            result = asyncio.run(self.service.import_ics(self.event, calendar(f"FREQ={frequency}")))
            self.assertIn(f"按 {frequency} 重复，太密集了", result)
        domain.make_event("Math", "2026-09-01 09:00", "2026-09-01 10:00", rrule="FREQ=DAILY;COUNT=5")

    def test_a_stored_dense_rule_expands_to_a_bounded_list_quickly(self) -> None:
        event = {"SUMMARY": "x", "DTSTART": "20260901T090000", "DTEND": "20260901T090001", "RRULE": "FREQ=SECONDLY"}
        start = datetime(2026, 9, 1, tzinfo=constants.LOCAL_TZ)
        began = time.perf_counter()
        found = occurrences._expand_event_occurrences(event, start, start + timedelta(days=7))
        self.assertLessEqual(len(found), constants.MAX_OCCURRENCES_PER_EVENT)
        self.assertLess(time.perf_counter() - began, 2.0)

    def test_find_refuses_ranges_longer_than_a_year(self) -> None:
        async def go() -> None:
            await self.service.edit(self.event, "create", course="数学", start_time="2026-09-01 09:00", end_time="2026-09-01 10:00")
            self.assertIn("最长 366 天", await self.service.find(self.event, time_range="2020-01-01..2030-01-01"))
            self.assertIn("最长 366 天", await self.service.find(self.event, time_range="2020-01-01 08:00..2030-01-01 08:00"))
            self.assertIn("数学", await self.service.find(self.event, time_range="2026-01-01..2026-12-31"))

        asyncio.run(go())


class MalformedRuleTests(ServiceCase):
    """Finding 3: an unreadable RRULE is refused on import and never breaks later saves."""

    package = PACKAGE

    def test_an_unreadable_rule_is_refused_on_import(self) -> None:
        result = asyncio.run(self.service.import_ics(self.event, calendar("FREQ=WEEKLY;BYDAY=XX", "物理")))
        self.assertIn("课程“物理”的重复规则（RRULE）无法识别", result)
        self.assertIsNone(asyncio.run(self.store.get_member("group:1", "100")))

    def test_a_stored_unreadable_rule_does_not_crash_edits_or_exports(self) -> None:
        async def go() -> None:
            await self.service.import_ics(self.event, calendar("FREQ=WEEKLY;COUNT=3"))
            info = await self.store.get_member("group:1", "100")
            # Data written before the check existed, or by an older version.
            info["events"][0]["RRULE"] = "FREQ=WEEKLY\\;BYDAY=XX"
            info["events"][0].pop("RAW_ICAL")
            await self.store.put_member("group:1", "100", info)
            created = await self.service.edit(
                self.event, "create", course="Art", start_time="2026-09-02 10:00", end_time="2026-09-02 11:00"
            )
            self.assertEqual(created, "不是有效的 iCalendar 文件。")
            exported = await self.service.export(self.actor("100", manager=True), "")
            self.assertIn("BEGIN:VCALENDAR", exported.text)
            bundle = await self.service.export(self.actor("100", manager=True), "all")
            self.assertTrue(bundle.path.is_file())

        asyncio.run(go())


class ToolMentionTests(ServiceCase):
    """Finding 5: a remembered mention is only used by a tool when its name matches."""

    package = PACKAGE

    def test_a_tool_does_not_fall_back_to_an_unrelated_mention(self) -> None:
        actor = self.service_module.Actor(
            scope="group:1", sender_id="100", is_group=True, is_manager=True,
            mentions=(("300", "Bob"),), exact_mentions=True,
        )
        create = {"course": "Art", "start_time": "2026-09-02 10:00", "end_time": "2026-09-02 11:00"}
        wrong = asyncio.run(self.service.edit(actor, "create", person="Alice", **create))
        self.assertIn("没有找到成员“Alice”", wrong)
        self.assertIsNone(asyncio.run(self.store.get_member("group:1", "300")))
        right = asyncio.run(self.service.edit(actor, "create", person="Bob", **create))
        self.assertIn("Bob(300)", right)


class ReplyFromAnotherChatTests(PluginCase):
    """Finding 6: a replied-to message from another chat is ignored."""

    def test_a_file_from_another_group_is_not_imported(self) -> None:
        file = [{"type": "file", "data": {"name": "a.ics", "url": CDN}}]
        self.bot.messages[5] = {"group_id": 2, "message": file}
        self.bot.messages[6] = {"message_type": "private", "user_id": 555, "message": file}
        for message_id in ("5", "6"):
            replies = self.reply("import_schedule", self.event("/import_schedule", segments=[{"type": "reply", "data": {"id": message_id}}]))
            self.assertTrue(replies[0].startswith("No .ics or .zip found"), replies)
        self.assertEqual(self.fetched, [])
        # In a private chat, the user's own message counts.
        self.bot.messages[7] = {"message_type": "private", "user_id": 100, "message": file}
        replies = self.reply("import_schedule", self.event("/import_schedule", group=False, segments=[{"type": "reply", "data": {"id": "7"}}]))
        self.assertEqual(replies, ["Saved the schedule of user100 (100): 1 event."])


class ExportNamingTests(PluginCase):
    """Findings 7 and 8: plural counts, and unique stored names with the same visible name."""

    def test_two_exports_of_one_member_never_share_a_file(self) -> None:
        self.listen(self.event(segments=[{"type": "file", "data": {"name": "a.ics", "url": CDN}}]))
        actor = self.plugin._actor(self.event())

        async def go():
            return await asyncio.gather(self.plugin.service.export(actor, ""), self.plugin.service.export(actor, ""))

        first, second = asyncio.run(go())
        self.assertEqual(first.filename, second.filename)
        self.assertEqual(first.filename, "schedule100.ics")
        self.assertNotEqual(first.path, second.path)
        self.assertTrue(first.path.name.endswith("-schedule100.ics"))

    def test_saved_fallback_counts_are_plural_aware(self) -> None:
        self.listen(self.event(segments=[{"type": "file", "data": {"name": "a.ics", "url": CDN}}]))
        replies = self.reply("export_schedule", self.event("/export_schedule all", owner=True))
        self.assertIn("(1 member, 1 event, kept for an hour)", replies[0])
