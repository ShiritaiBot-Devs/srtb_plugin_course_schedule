"""The ShiritaiBot surface: who is a manager, @ mentions, auto-import, replies with pictures."""

from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from pathlib import Path

import httpx
from _plugin_loader import Context, MessageEvent, PluginSettings, PublicError, ToolContext, load_plugin_module

PACKAGE = "course_schedule_main_test_plugin"
main = load_plugin_module(PACKAGE, "main")
sqlite_store = load_plugin_module(PACKAGE, "sqlite_store")

ICS = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:1\r\nSUMMARY:Math\r\n"
    "DTSTART;TZID=Asia/Shanghai:20260901T090000\r\nDTEND;TZID=Asia/Shanghai:20260901T100000\r\n"
    "END:VEVENT\r\nEND:VCALENDAR\r\n"
)
CDN = "https://multimedia.nt.qq.com.cn/download?f=1"


class FakeOneBot:
    def __init__(self) -> None:
        self.self_id = "999"
        self.role = "member"
        self.calls: list[tuple[str, dict]] = []
        self.messages: dict[int, list] = {}

    async def call(self, action: str, params: dict):
        self.calls.append((action, params))
        if action == "get_group_member_info":
            return {"role": self.role}
        if action == "get_msg":
            return self.messages.get(params["message_id"], {})
        return {}


class PluginCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.bot = FakeOneBot()
        self.settings = PluginSettings({"fetch_avatars": False})
        self.plugin = main.CourseSchedulePlugin(
            Context(Path(self.temp.name), "en", platforms={"qq": self.bot}), self.settings
        )
        self.fetched: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.fetched.append(str(request.url))
            return httpx.Response(200, content=ICS.encode())

        self.plugin.qq._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def tearDown(self) -> None:
        asyncio.run(self.plugin.terminate())
        self.temp.cleanup()

    def event(self, text: str = "", sender: str = "100", *, role: str = "member", owner: bool = False,
              group: bool = True, segments=None) -> MessageEvent:
        scope = "group:qq:1" if group else f"private:qq:{sender}"
        return MessageEvent(
            session=scope, text=text, sender_id=sender, sender_name=f"user{sender}", adapter="qq",
            group_id="1" if group else "", channel_ref=scope, is_owner=owner, segments=segments or [],
            raw={"self_id": "999", "sender": {"role": role}},
        )

    def listen(self, event: MessageEvent) -> None:
        """Run the listener and the import task it starts, in one loop."""

        async def go() -> None:
            await self.plugin.on_message(event)
            await asyncio.gather(*list(self.plugin._tasks))

        asyncio.run(go())

    def reply(self, method: str, event: MessageEvent) -> list[str]:
        async def go() -> list[str]:
            return [result.text async for result in getattr(self.plugin, method)(event)]

        return asyncio.run(go())


class ManagerTests(PluginCase):
    def test_owner_and_group_admins_are_managers(self) -> None:
        self.assertTrue(self.plugin._actor(self.event(owner=True)).is_manager)
        self.assertTrue(self.plugin._actor(self.event(role="owner")).is_manager)
        self.assertTrue(self.plugin._actor(self.event(role="admin")).is_manager)
        self.assertFalse(self.plugin._actor(self.event(role="member")).is_manager)
        # A private chat has no group role.
        self.assertFalse(self.plugin._actor(self.event(role="admin", group=False)).is_manager)
        self.settings["group_admins_manage"] = False
        self.assertFalse(self.plugin._actor(self.event(role="admin")).is_manager)
        self.assertTrue(self.plugin._actor(self.event(owner=True)).is_manager)

    def test_tool_calls_look_the_role_up_on_the_platform(self) -> None:
        ctx = ToolContext(session="group:qq:1", actor="100", group=True)
        self.assertFalse(asyncio.run(self.plugin._tool_actor(ctx)).is_manager)
        self.bot.role = "admin"
        self.plugin.qq._roles.clear()
        self.assertTrue(asyncio.run(self.plugin._tool_actor(ctx)).is_manager)
        self.assertEqual(self.bot.calls[-1], ("get_group_member_info", {"group_id": 1, "user_id": 100}))
        self.settings["group_admins_manage"] = False
        self.assertFalse(asyncio.run(self.plugin._tool_actor(ctx)).is_manager)
        owner = ToolContext(session="web:abc", actor="owner", owner=True)
        actor = asyncio.run(self.plugin._tool_actor(owner))
        self.assertTrue(actor.is_manager)
        self.assertFalse(actor.is_group)

    def test_a_member_cannot_use_the_tool_on_someone_else(self) -> None:
        async def go() -> tuple[str, str]:
            admin = ToolContext(session="group:qq:1", actor="100", group=True, owner=True)
            await self.plugin.course_edit(admin, "create", person="200", member_name="Bob", course="Art",
                                          start_time="2026-09-01 10:00", end_time="2026-09-01 11:00")
            member = ToolContext(session="group:qq:1", actor="300", group=True)
            denied = await self.plugin.course_edit(member, "delete", person="200", course_id=1)
            still = await self.plugin.course_find(member, person="200")
            return denied, still

        denied, still = asyncio.run(go())
        self.assertIn("needs a manager", denied)
        self.assertIn("Art", still)


class MentionTests(PluginCase):
    AT = [{"type": "at", "data": {"qq": "999"}}, {"type": "text", "data": {"text": " "}},
          {"type": "at", "data": {"qq": "200", "name": "Bob"}}]

    def test_command_mentions_come_from_segments(self) -> None:
        replies = self.reply("day_off", self.event("/day_off 2026-12-25", role="admin", segments=self.AT))
        self.assertEqual(replies, ["Marked 2026-12-25 as a day off (200): all classes are cancelled."])

    def test_a_tool_call_sees_the_mentions_of_the_message_that_started_it(self) -> None:
        asyncio.run(self.plugin.on_message(self.event("@Bob add Art for him", owner=True, segments=self.AT)))
        ctx = ToolContext(session="group:qq:1", actor="100", group=True, owner=True)
        result = asyncio.run(self.plugin.course_edit(ctx, "create", person="Bob", course="Art",
                                                     start_time="2026-09-01 10:00", end_time="2026-09-01 11:00"))
        self.assertIn("Bob (200)", result)
        # Another sender, or a later message without the @, does not see them.
        self.assertEqual(self.plugin._recent_mentions("group:qq:1", "300"), ())
        asyncio.run(self.plugin.on_message(self.event("thanks", owner=True)))
        self.assertEqual(self.plugin._recent_mentions("group:qq:1", "100"), ())

    def test_the_mention_cache_is_bounded(self) -> None:
        for index in range(main.MENTION_CACHE_SIZE + 20):
            asyncio.run(self.plugin.on_message(self.event("hi", str(1000 + index), segments=self.AT)))
        self.assertLessEqual(len(self.plugin._mentions), main.MENTION_CACHE_SIZE)


class AutoImportTests(PluginCase):
    def file(self, name: str) -> list[dict]:
        return [{"type": "file", "data": {"name": name, "url": CDN, "file_size": 400}}]

    def test_a_posted_ics_file_is_imported_and_not_passed_on(self) -> None:
        event = self.event(segments=self.file("my.ics"))
        self.listen(event)
        self.assertEqual(event.sent, ["Saved the schedule of user100 (100): 1 event."])
        self.assertTrue(event.is_stopped)
        self.assertEqual(self.fetched, [CDN])

    def test_other_messages_are_untouched(self) -> None:
        for event in (
            self.event("hello"),
            self.event("/classes", segments=self.file("my.ics")),
            self.event(segments=self.file("all.zip")),
            self.event(segments=self.file("notes.pdf")),
        ):
            asyncio.run(self.plugin.on_message(event))
            self.assertEqual(event.sent, [])
            self.assertFalse(event.is_stopped)
        self.assertEqual(self.fetched, [])

    def test_the_setting_turns_it_off(self) -> None:
        self.settings["auto_import"] = False
        event = self.event(segments=self.file("my.ics"))
        asyncio.run(self.plugin.on_message(event))
        self.assertEqual((event.sent, self.fetched), ([], []))

    def test_import_command_reads_a_replied_to_file(self) -> None:
        self.bot.messages[77] = {"group_id": 1, "message": self.file("schedule200.ics")}
        replies = self.reply("import_schedule", self.event("/import_schedule", role="admin",
                                                          segments=[{"type": "reply", "data": {"id": "77"}}]))
        self.assertEqual(replies, ["Saved the schedule of 200 (200): 1 event."])
        self.assertIn(("get_msg", {"message_id": 77}), self.bot.calls)

    def test_a_member_zip_is_refused_before_any_download(self) -> None:
        replies = self.reply("import_schedule", self.event("/import_schedule", segments=self.file("all.zip")))
        self.assertEqual(replies, ["Importing a .zip needs a manager (group owner, group admin or the bot owner)."])
        self.assertEqual(self.fetched, [])


class MediaTests(PluginCase):
    def seed(self) -> None:
        self.listen(self.event(segments=[{"type": "file", "data": {"name": "a.ics", "url": CDN}}]))

    def test_text_until_the_host_can_send_pictures(self) -> None:
        self.seed()
        replies = self.reply("classes", self.event("/classes 2026-09-01"))
        self.assertTrue(replies[0].startswith("Classes · Tuesday 2026-09-01"), replies)
        self.assertFalse(any(Path(self.temp.name, "images").glob("*.jpg")))

    def test_pictures_when_the_host_has_image_result(self) -> None:
        self.seed()
        sent: list[Path] = []

        class ImageEvent(MessageEvent):
            def image_result(self, path):
                sent.append(Path(path))
                return self.plain_result("<image>")

        event = ImageEvent(**{**self.event("/classes 2026-09-01").__dict__, "sent": [], "_stopped": False})
        self.assertEqual(self.reply("classes", event), ["<image>"])
        self.assertTrue(sent[0].is_file())
        self.assertEqual(sent[0].parent, Path(self.temp.name, "images"))

    def test_a_failing_image_reply_falls_back_to_text(self) -> None:
        self.seed()

        class BrokenEvent(MessageEvent):
            def image_result(self, path):
                raise RuntimeError("no")

        event = BrokenEvent(**{**self.event("/class_rank 2026-09-01").__dict__, "sent": [], "_stopped": False})
        replies = self.reply("class_rank", event)
        self.assertTrue(replies[0].startswith("Class-hours ranking"), replies)
        self.assertTrue(any("Sending the image failed" in line for line in self.plugin.logger.lines))

    def test_export_falls_back_to_the_ics_text(self) -> None:
        self.seed()
        replies = self.reply("export_schedule", self.event("/export_schedule"))
        self.assertTrue(replies[0].startswith("The plugin can't send files yet. Here is schedule100.ics"))
        self.assertIn("BEGIN:VCALENDAR", replies[0])


class RichHostTests(PluginCase):
    """A host with context.download and context.replied_segments (the rich-reply API)."""

    def setUp(self) -> None:
        super().setUp()
        self.downloads: list[tuple] = []
        self.replied: list = []

        async def download(event, segment, max_bytes=16 * 1024 * 1024):
            self.downloads.append((event.sender_id, segment, max_bytes))
            if segment["data"].get("name") == "broken.ics":
                raise PublicError("The file has expired.")
            return ICS.encode()

        async def replied_segments(event):
            return self.replied

        self.plugin.context.download = download
        self.plugin.context.replied_segments = replied_segments

    def test_the_host_downloads_instead_of_the_plugin(self) -> None:
        segment = {"type": "file", "data": {"name": "a.ics", "file_id": "f1"}}
        event = self.event(segments=[segment])
        self.listen(event)
        self.assertEqual(event.sent, ["Saved the schedule of user100 (100): 1 event."])
        self.assertEqual(self.downloads, [("100", segment, 2 * 1024 * 1024)])
        self.assertEqual((self.fetched, self.bot.calls), ([], []))

    def test_feishu_file_segments_import_through_the_host(self) -> None:
        # Feishu events carry OneBot-style segments with a file key (ShiritaiBot main b9ad6da).
        segment = {"type": "file", "data": {"key": "file_v3_abc", "name": "fall.ics", "message_id": "om_1"}}
        event = MessageEvent(
            session="feishu:group:oc_1", text="", sender_id="ou_1", sender_name="Ada", platform="feishu",
            adapter="feishu-main", group_id="oc_1", channel_ref="feishu:group:oc_1", is_wake=False, segments=[segment],
        )
        self.listen(event)
        self.assertEqual(event.sent, ["Saved the schedule of Ada (ou_1): 1 event."])
        self.assertEqual(self.downloads, [("ou_1", segment, 2 * 1024 * 1024)])
        # No group roles on Feishu: only the owner manages there.
        self.assertFalse(self.plugin._actor(event).is_manager)

    def test_host_errors_reach_the_user(self) -> None:
        event = self.event(segments=[{"type": "file", "data": {"name": "broken.ics"}}])
        self.listen(event)
        self.assertEqual(event.sent, ["Import failed: The file has expired."])

    def test_replied_files_come_from_the_host(self) -> None:
        self.replied = [{"type": "file", "data": {"name": "all.zip", "file_id": "z"}}]
        replies = self.reply("import_schedule", self.event("/import_schedule", segments=[{"type": "reply", "data": {"id": "9"}}]))
        # A member's .zip is refused before anything is downloaded.
        self.assertEqual(replies, ["Importing a .zip needs a manager (group owner, group admin or the bot owner)."])
        self.assertEqual((self.downloads, self.bot.calls), ([], []))


class RegistrationTests(unittest.TestCase):
    def test_english_names_with_the_original_chinese_aliases(self) -> None:
        api = __import__("shiritaibot.api", fromlist=["hook"])
        commands = {options["name"]: options["aliases"] for kind, _name, options in api.hook.registry if kind == "command"}
        expected = {
            "classes": {"课表"},
            "classes_today": {"今日课表"},
            "classes_tomorrow": {"明日课表"},
            "class_rank": {"上课时长榜", "上课排行", "本周上课排行", "学习时长榜"},
            "day_off": {"休假", "放假"},
            "swap_day": {"调休", "补课", "调课"},
            "clear_day": {"销假", "取消休假", "取消调休"},
            "days_off": {"假期", "假期列表", "调休列表", "休假列表"},
            "import_schedule": {"导入课表"},
            "export_schedule": {"导出课表"},
            "missing_schedules": {"未导入课表"},
        }
        self.assertEqual(commands, expected)


class BlockingTests(unittest.TestCase):
    def test_sqlite_never_runs_on_the_event_loop_thread(self) -> None:
        threads: list[int] = []
        store = sqlite_store.SQLiteScheduleStore(Path(tempfile.mkdtemp()) / "db.sqlite3")
        real_connect = store._connect

        def connect():
            threads.append(threading.get_ident())
            return real_connect()

        store._connect = connect

        async def go() -> int:
            await store.put_member("group:1", "100", {"name": "a", "events": []})
            await store.get_member("group:1", "100")
            await store.get_scope_members("group:1")
            await store.set_day_override("group:1", "*", "2026-10-01", "holiday")
            await store.list_day_overrides("group:1")
            return threading.get_ident()

        loop_thread = asyncio.run(go())
        self.assertGreaterEqual(len(threads), 5)
        self.assertNotIn(loop_thread, threads)


if __name__ == "__main__":
    unittest.main()
