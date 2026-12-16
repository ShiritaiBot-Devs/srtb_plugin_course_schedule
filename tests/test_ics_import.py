"""ICS import boundary: who may import whose schedule, and under what name."""

from __future__ import annotations

import asyncio
import unittest

from _service import ServiceCase

PACKAGE = "course_schedule_import_test_plugin"

SAMPLE_ICS = """BEGIN:VCALENDAR\r
VERSION:2.0\r
BEGIN:VEVENT\r
UID:course-1\r
DTSTART;TZID=Asia/Shanghai:20260831T090000\r
DTEND;TZID=Asia/Shanghai:20260831T103000\r
SUMMARY:高等数学\r
END:VEVENT\r
END:VCALENDAR\r
"""



class IcsImportTests(ServiceCase):
    package = PACKAGE

    def _member(self, user_id: str):
        return asyncio.run(self.service.store.get_member("group:1", user_id))

    def test_imports_for_the_sender_under_their_own_name(self) -> None:
        async def scenario() -> None:
            result = await self.service.import_ics(self.actor("100"), SAMPLE_ICS, "schedule.ics")
            self.assertIn("已保存", result)
            info = await self.service.store.get_member("group:1", "100")
            self.assertEqual(info["name"], "小明")
            self.assertEqual(info["uploader_id"], "100")
            self.assertEqual(len(info["events"]), 1)

        asyncio.run(scenario())

    def test_another_members_file_needs_admin_rights(self) -> None:
        """`schedule<QQ号>.ics` addresses someone else's row, so it is an edit."""

        async def scenario() -> None:
            denied = await self.service.import_ics(self.actor("100"), SAMPLE_ICS, "schedule200.ics")
            self.assertIn("需要管理员", denied)
            self.assertIsNone(await self.service.store.get_member("group:1", "200"))

            allowed = await self.service.import_ics(self.actor("100", manager=True), SAMPLE_ICS, "schedule200.ics")
            self.assertIn("已保存", allowed)
            info = await self.service.store.get_member("group:1", "200")
            self.assertEqual(len(info["events"]), 1)

        asyncio.run(scenario())

    def test_private_chat_cannot_import_for_someone_else(self) -> None:
        async def scenario() -> None:
            result = await self.service.import_ics(self.actor("100", group=False, manager=True), SAMPLE_ICS, "schedule200.ics")
            self.assertIn("私聊只能导入自己的课表", result)

        asyncio.run(scenario())

    def test_importing_for_another_member_never_uses_the_uploaders_nickname(self) -> None:
        async def scenario() -> None:
            # The uploader is 小明(100); the row belongs to 200 and the file
            # carries no name for them, so the QQ号 is the only safe label.
            await self.service.import_ics(self.actor("100", manager=True), SAMPLE_ICS, "schedule200.ics")
            info = await self.service.store.get_member("group:1", "200")
            self.assertEqual(info["name"], "200")

        asyncio.run(scenario())

    def test_an_existing_name_survives_a_reimport(self) -> None:
        async def scenario() -> None:
            await self.service.import_ics(self.actor("100", manager=True), SAMPLE_ICS, "schedule200.ics")
            await self.service.edit(
                self.actor("100", manager=True),
                "update",
                person="200",
                course_id=0,
                member_name="小红",
            )
            await self.service.import_ics(self.actor("100", manager=True), SAMPLE_ICS, "schedule200.ics")
            info = await self.service.store.get_member("group:1", "200")
            self.assertEqual(info["name"], "小红")

        asyncio.run(scenario())

    def test_rejects_content_without_vevent(self) -> None:
        async def scenario() -> None:
            result = await self.service.import_ics(self.actor("100"), "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
            self.assertIn("没有 VEVENT", result)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
