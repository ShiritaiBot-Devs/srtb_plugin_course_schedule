"""Group members without a schedule (replaces the original WebUI's batch-create list)."""

from __future__ import annotations

import asyncio
import unittest

from _plugin_loader import load_plugin_module
from _service import ServiceCase

PACKAGE = "course_schedule_group_members_test_plugin"
platform_module = load_plugin_module(PACKAGE, "platform")
errors = load_plugin_module(PACKAGE, "errors")


def _member(user_id, nickname="", card="", role="member") -> dict:
    return {"user_id": user_id, "nickname": nickname, "card": card, "role": role}


class FakeOneBot:
    def __init__(self, *, members=None, error: str = "", role: str = "member"):
        self.members = members or []
        self.error = error
        self.role = role
        self.calls: list[tuple[str, dict]] = []

    async def call(self, action: str, params: dict):
        self.calls.append((action, params))
        if self.error:
            raise RuntimeError(self.error)
        if action == "get_group_member_list":
            return self.members
        if action == "get_group_member_info":
            return {"user_id": params["user_id"], "role": self.role}
        return {}


class GroupMemberTests(ServiceCase):
    package = PACKAGE

    def setUp(self) -> None:
        super().setUp()
        self.bot = FakeOneBot(
            members=[
                _member(100, nickname="小明", card="小明"),
                _member(200, nickname="小红"),
                _member(300, nickname="小刚", role="admin"),
            ]
        )
        self.qq = platform_module.QQPlatform(lambda adapter: self.bot if adapter == "qq" else None)

    def test_normalizes_names_and_skips_unusable_ids(self) -> None:
        rows = platform_module.QQPlatform.normalize_members(
            [
                _member(100, nickname="昵称", card="群名片"),
                _member("", nickname="空号"),
                _member("abc", nickname="非数字"),
                _member(100, nickname="重复"),
                "junk",
            ]
        )
        self.assertEqual(rows, [{"user_id": "100", "name": "群名片", "role": "member"}])
        self.assertEqual(platform_module.QQPlatform.normalize_members({"data": [_member(5)]})[0]["user_id"], "5")

    def test_lists_members_without_a_schedule_and_caches_the_list(self) -> None:
        async def scenario() -> None:
            await self.service.edit(self.actor("200"), "create", course="数学", start_time="2026-09-01 08:00", end_time="2026-09-01 09:00")
            members = await self.qq.group_members("qq", "1")
            text = await self.service.missing_text(self.event, members)
            self.assertEqual(text, "还没有导入课表的群成员（2/3）：\n小明(100)、小刚(300)")
            await self.qq.group_members("qq", "1")
            self.assertEqual(self.bot.calls, [("get_group_member_list", {"group_id": 1})])

            await self.service.edit(self.actor("100"), "create", course="数学", start_time="2026-09-01 08:00", end_time="2026-09-01 09:00")
            await self.service.edit(self.actor("300"), "create", course="数学", start_time="2026-09-01 08:00", end_time="2026-09-01 09:00")
            self.assertEqual(await self.service.missing_text(self.event, members), "群里的 3 位成员都已经导入了课表。")

        asyncio.run(scenario())

    def test_reports_when_the_platform_cannot_answer(self) -> None:
        async def scenario() -> None:
            with self.assertRaises(errors.UserError) as caught:
                await self.qq.group_members("gone", "1")
            self.assertEqual(caught.exception.key, "platform.unavailable")
            self.bot.error = "not in group"
            with self.assertRaises(errors.UserError) as caught:
                await self.qq.group_members("qq", "2")
            self.assertEqual(caught.exception.key, "platform.memberListFailed")
            self.bot.error, self.bot.members = "", []
            with self.assertRaises(errors.UserError) as caught:
                await self.qq.group_members("qq", "3")
            self.assertEqual(caught.exception.key, "platform.memberListEmpty")

        asyncio.run(scenario())

    def test_member_role_is_cached_and_fails_closed(self) -> None:
        async def scenario() -> None:
            self.bot.role = "admin"
            self.assertEqual(await self.qq.member_role("qq", "1", "300"), "admin")
            self.assertEqual(await self.qq.member_role("qq", "1", "300"), "admin")
            self.assertEqual(len(self.bot.calls), 1)
            self.bot.error = "offline"
            self.assertEqual(await self.qq.member_role("qq", "1", "400"), "")
            # Not a QQ group or user: never asked.
            self.assertEqual(await self.qq.member_role("qq", "web", "owner"), "")
            self.assertEqual(len(self.bot.calls), 2)

        asyncio.run(scenario())

    def test_a_long_list_is_clipped(self) -> None:
        async def scenario() -> None:
            members = [{"user_id": str(1000 + index), "name": f"成员{index}"} for index in range(60)]
            text = await self.service.missing_text(self.event, members)
            self.assertIn("（60/60）", text)
            self.assertTrue(text.endswith("……还有 10 人"))

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
