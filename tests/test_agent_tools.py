from __future__ import annotations

import asyncio
import unittest

from _plugin_loader import load_plugin_module
from _service import ServiceCase

PACKAGE = "course_schedule_agent_test_plugin"
texts = load_plugin_module(PACKAGE, "texts")




class AgentToolTests(ServiceCase):
    package = PACKAGE

    def test_edit_create_find_update_delete_and_clear(self) -> None:
        async def scenario() -> None:
            created = await self.service.edit(
                self.event,
                "create",
                course="数学",
                start_time="2026-09-01 09:00",
                end_time="2026-09-01 10:30",
                location="A101",
                description="带练习",
            )
            self.assertIn("已新增", created)

            found = await self.service.find(
                self.event, person="小明", field_name="课程", value="数学"
            )
            self.assertIn("course_id=1", found)
            self.assertIn("时长：90分钟", found)

            updated = await self.service.edit(
                self.event,
                "修改",
                course_id=1,
                course="高等数学",
                clear_fields="地点,备注",
            )
            self.assertIn("已更新", updated)
            info = await self.service.store.get_member("group:1", "100")
            self.assertEqual(info["events"][0]["SUMMARY"], "高等数学")
            self.assertNotIn("LOCATION", info["events"][0])
            self.assertNotIn("DESCRIPTION", info["events"][0])

            deleted = await self.service.edit(
                self.event, "delete", course_id=1
            )
            self.assertIn("已删除", deleted)
            info = await self.service.store.get_member("group:1", "100")
            self.assertEqual(info["events"], [])

        asyncio.run(scenario())

    def test_find_expands_recurrence_and_supports_all_members(self) -> None:
        async def scenario() -> None:
            await self.service.edit(
                self.event,
                "add",
                course="英语",
                start_time="2026-09-01 09:00",
                end_time="2026-09-01 10:00",
                rrule="FREQ=WEEKLY;BYDAY=TU",
            )
            admin_event = self.actor("100", manager=True)
            await self.service.edit(
                admin_event,
                "add",
                person="200",
                member_name="小红",
                course="物理",
                start_time="2026-09-02 11:00",
                end_time="2026-09-02 12:00",
            )

            next_week = await self.service.find(
                self.event, time_range="2026-09-08"
            )
            self.assertIn("英语", next_week)
            self.assertNotIn("物理", next_week)

            own_member = await self.service.find(self.event)
            self.assertIn("小明(100)", own_member)
            self.assertNotIn("小红(200)", own_member)

            all_members = await self.service.find(
                self.event, person="all"
            )
            self.assertIn("成员列表（2 人）", all_members)
            self.assertIn("小明(100)", all_members)
            self.assertIn("小红(200)", all_members)

        asyncio.run(scenario())

    def test_only_admin_can_edit_another_group_member(self) -> None:
        async def scenario() -> None:
            admin_event = self.actor("100", manager=True)
            await self.service.edit(
                admin_event,
                "create",
                person="200",
                course="物理",
                start_time="2026-09-01 11:00",
                end_time="2026-09-01 12:00",
            )
            denied = await self.service.edit(
                self.event,
                "update",
                person="200",
                course_id=1,
                course="化学",
            )
            self.assertIn("需要管理员", denied)

            allowed = await self.service.edit(
                admin_event,
                "update",
                person="200",
                course_id=1,
                course="化学",
            )
            self.assertIn("已更新", allowed)
            info = await self.service.store.get_member("group:1", "200")
            self.assertEqual(info["events"][0]["SUMMARY"], "化学")

        asyncio.run(scenario())

    def test_admin_can_create_unknown_nickname_from_message_mention(self) -> None:
        async def scenario() -> None:
            admin_event = self.actor("100", manager=True, mentions=(("200", "小麻瓜"),))
            result = await self.service.edit(
                admin_event,
                "create",
                person="小麻瓜",
                member_name="小麻瓜",
                course="复变函数",
                start_time="2026-09-01 08:00",
                end_time="2026-09-01 09:45",
            )
            self.assertIn("已新增", result)
            info = await self.service.store.get_member("group:1", "200")
            self.assertEqual(info["name"], "小麻瓜")
            self.assertEqual(info["events"][0]["SUMMARY"], "复变函数")

        asyncio.run(scenario())


    def test_rank_board_orders_members_by_hours(self) -> None:
        async def scenario() -> None:
            await self.service.edit(
                self.event,
                "create",
                course="数学",
                start_time="2026-09-01 09:00",
                end_time="2026-09-01 11:00",
            )
            admin_event = self.actor("100", manager=True)
            await self.service.edit(
                admin_event,
                "create",
                person="200",
                member_name="小红",
                course="英语",
                start_time="2026-09-01 09:00",
                end_time="2026-09-01 10:00",
            )

            view = await self.service.rank_view(self.event, "2026-09-01..2026-09-01", render=False)
            lines = view.text.splitlines()
            self.assertIn("2026-09-01", lines[1])
            self.assertEqual(lines[2], "1. 小明：2小时（1 节 · 1 门课）")
            self.assertEqual(lines[3], "2. 小红：1小时（1 节 · 1 门课）")

            # A window that excludes September has nothing to rank.
            empty = await self.service.rank_view(self.event, "2026-01-01..2026-01-07", render=False)
            self.assertEqual(empty.text, "当前会话还没有可统计的课程。")

        asyncio.run(scenario())

    def test_rank_board_rejects_bad_and_overlong_periods(self) -> None:
        async def scenario() -> None:
            await self.service.edit(
                self.event,
                "create",
                course="数学",
                start_time="2026-09-01 09:00",
                end_time="2026-09-01 10:00",
            )
            bad = await self.service.rank_view(self.event, "昨天下午", render=False)
            self.assertIn("无法识别统计范围", bad.text)
            long = await self.service.rank_view(self.event, "2020-01-01..2030-01-01", render=False)
            self.assertIn("统计范围最长", long.text)

        asyncio.run(scenario())

    def test_find_accepts_a_full_datetime_range(self) -> None:
        async def scenario() -> None:
            await self.service.edit(
                self.event,
                "create",
                course="数学",
                start_time="2026-09-01 09:00",
                end_time="2026-09-01 10:30",
            )
            inside = await self.service.find(
                self.event, time_range="2026-09-01 08:00..2026-09-01 12:00"
            )
            self.assertIn("数学", inside)

            outside = await self.service.find(
                self.event, time_range="2026-09-01 11:00..2026-09-01 12:00"
            )
            self.assertIn("没有找到符合条件的课程", outside)

        asyncio.run(scenario())

    def test_find_reports_a_bad_filter_value_even_when_nothing_matches(self) -> None:
        async def scenario() -> None:
            await self.service.edit(
                self.event,
                "create",
                course="数学",
                start_time="2026-09-01 09:00",
                end_time="2026-09-01 10:30",
            )
            # The value is unusable, so the error must not be reported as an
            # empty result just because no row happened to match.
            bad_duration = await self.service.find(
                self.event, field_name="duration", value="一小时"
            )
            self.assertIn("duration value 应为分钟数", bad_duration)

            bad_weekday = await self.service.find(
                self.event, field_name="weekday", value="周八"
            )
            self.assertIn("weekday value", bad_weekday)

            bad_date = await self.service.find(
                self.event, field_name="date", value="9月1日"
            )
            self.assertIn("date value 应使用 YYYY-MM-DD", bad_date)

        asyncio.run(scenario())

    def test_find_filters_by_status_alias_and_duration(self) -> None:
        async def scenario() -> None:
            await self.service.edit(
                self.event,
                "create",
                course="数学",
                start_time="2026-09-01 09:00",
                end_time="2026-09-01 10:30",
            )
            past = await self.service.find(
                self.event, field_name="status", value="已结束"
            )
            self.assertIn("数学", past)
            self.assertIn("status=past", past)

            matching = await self.service.find(
                self.event, field_name="duration", value="90"
            )
            self.assertIn("数学", matching)

            missing = await self.service.find(
                self.event, field_name="duration", value="45"
            )
            self.assertIn("没有找到符合条件的课程", missing)

        asyncio.run(scenario())

    def test_command_tail_reads_the_whole_rest_of_the_message(self) -> None:
        # ShiritaiBot re-joins the bound text with shlex; commands read the raw tail.
        self.assertEqual(texts.command_tail("/上课时长榜 2026-09-01 .. 2026-09-30"), "2026-09-01 .. 2026-09-30")
        self.assertEqual(texts.command_tail("/调休 2026-10-11 2026-10-08 小明"), "2026-10-11 2026-10-08 小明")
        self.assertEqual(texts.command_tail("/classes Sep 17's"), "Sep 17's")
        self.assertEqual(texts.command_tail("/上课时长榜"), "")
        self.assertEqual(texts.command_tail(""), "")

    def test_mentions_come_from_segments_without_bot_sender_or_all(self) -> None:
        segments = [
            {"type": "at", "data": {"qq": "999"}},
            {"type": "text", "data": {"text": " /休假 明天 "}},
            {"type": "at", "data": {"qq": "200", "name": "@小红"}},
            {"type": "at", "data": {"qq": "200", "name": "小红"}},
            {"type": "at", "data": {"qq": "100"}},
            {"type": "at", "data": {"qq": "all"}},
        ]
        self.assertEqual(
            texts.mentions_from_segments(segments, sender_id="100", bot_id="999"), (("200", "小红"),)
        )
        self.assertEqual(texts.mentions_from_segments("not a list"), ())


if __name__ == "__main__":
    unittest.main()
