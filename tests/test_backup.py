"""Import and export: pack a chat's members into an .ics bundle or a raw backup, and read it back.

Covers the archive formats themselves and the chat-side service calls
(/export_schedule, /import_schedule): what an export contains, what an import
writes back, and which files an import refuses instead of guessing.
"""

from __future__ import annotations

import asyncio
import io
import json
import unittest
import zipfile
from unittest import mock

from _plugin_loader import load_plugin_module
from _service import ServiceCase

PACKAGE = "course_schedule_backup_test_plugin"
backup = load_plugin_module(PACKAGE, "backup")

SAMPLE_ICS = """BEGIN:VCALENDAR\r
VERSION:2.0\r
X-WR-CALNAME:导入的课表\r
BEGIN:VTIMEZONE\r
TZID:Asia/Shanghai\r
END:VTIMEZONE\r
BEGIN:VEVENT\r
UID:course-1\r
DTSTART;TZID=Asia/Shanghai:20260831T090000\r
DTEND;TZID=Asia/Shanghai:20260831T103000\r
RRULE:FREQ=WEEKLY;BYDAY=MO\r
RDATE;TZID=Asia/Shanghai:20260901T090000\r
SUMMARY:高等数学\r
LOCATION:A101\r
END:VEVENT\r
END:VCALENDAR\r
"""


def _open_zip(content: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(content))


class ArchiveTestCase(ServiceCase):
    package = PACKAGE

    def run_async(self, coroutine):
        return asyncio.run(coroutine)

    def in_scope(self, scope: str, sender: str = "100", *, manager: bool = True):
        return self.actor(sender, manager=manager, scope=scope)

    async def add_member(self, scope: str, user_id: str, name: str, ics: str = SAMPLE_ICS) -> None:
        await self.service._store_member_ics(scope, user_id, ics, name=name, actor_id=user_id)

    async def mark(self, scope, user_id, day, kind, source_day=""):
        await self.store.set_day_override(
            scope, user_id, day, kind, source_day=source_day,
            created_by="100", created_at="2026-09-21T00:00:00+00:00",
        )

    async def export_bytes(self, scope: str, query: str) -> tuple[str, bytes]:
        export = await self.service.export(self.in_scope(scope), query)
        self.assertNotIsInstance(export, str, export)
        return export.filename, export.path.read_bytes()


class IcsBundleExportTests(ArchiveTestCase):
    def test_export_member_ics_follows_the_group_file_convention(self) -> None:
        async def scenario() -> None:
            await self.add_member("group:1", "100", "小明")
            filename, payload = await self.export_bytes("group:1", "")
            self.assertEqual(filename, "schedule100.ics")
            content = payload.decode("utf-8")
            self.assertTrue(content.startswith("BEGIN:VCALENDAR"))
            # The calendar is named after the member, and the recurrence plus
            # the unmodelled RDATE survive the export.
            self.assertIn("X-WR-CALNAME:小明的课表", content)
            self.assertIn("RRULE:FREQ=WEEKLY;BYDAY=MO", content)
            self.assertIn("RDATE;TZID=Asia/Shanghai:20260901T090000", content)
            # Small enough to be pasted as the text fallback.
            export = await self.service.export(self.in_scope("group:1"), "小明")
            self.assertEqual(export.text, content)

        self.run_async(scenario())

    def test_bundle_holds_one_ics_per_member_plus_a_manifest(self) -> None:
        async def scenario() -> None:
            await self.add_member("group:1", "100", "小明")
            await self.add_member("group:1", "200", "小红")
            filename, payload = await self.export_bytes("group:1", "all")
            self.assertTrue(filename.startswith("course-schedule-ics-group-1-"))
            self.assertTrue(filename.endswith(".zip"))
            single = (await self.export_bytes("group:1", "100"))[1].decode("utf-8")
            with _open_zip(payload) as archive:
                names = sorted(archive.namelist())
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
                self.assertEqual(names, ["README.txt", "manifest.json", "schedule100.ics", "schedule200.ics"])
                self.assertEqual(archive.read("schedule100.ics").decode("utf-8"), single)
                self.assertIn("/导入课表", archive.read("README.txt").decode("utf-8"))
            self.assertEqual(manifest["format"], backup.ICS_BUNDLE_FORMAT)
            self.assertEqual(manifest["scope_id"], "group:1")
            self.assertEqual(manifest["member_count"], 2)
            self.assertEqual(manifest["event_count"], 2)
            self.assertEqual(
                [(row["user_id"], row["name"]) for row in manifest["members"]],
                [("100", "小明"), ("200", "小红")],
            )

        self.run_async(scenario())

    def test_export_rejects_bad_requests(self) -> None:
        async def scenario() -> None:
            empty = await self.service.export(self.in_scope("group:1"), "all")
            self.assertEqual(empty, "当前会话还没有保存任何课程表。")

            await self.add_member("group:1", "100", "小明")
            denied = await self.service.export(self.in_scope("group:1", manager=False), "all")
            self.assertIn("需要管理员", denied)
            denied = await self.service.export(self.in_scope("group:1", manager=False), "backup")
            self.assertIn("需要管理员", denied)
            missing = await self.service.export(self.in_scope("group:1"), "999")
            self.assertIn("没有找到成员", missing)
            # "ics" alone is only the format: a member still gets their own file.
            own = await self.service.export(self.in_scope("group:1", manager=False), "ics")
            self.assertEqual(own.filename, "schedule100.ics")
            # Any member may export one member's .ics: course_find already shows it.
            other = await self.service.export(self.in_scope("group:1", "200", manager=False), "小明")
            self.assertEqual(other.filename, "schedule100.ics")

        self.run_async(scenario())


class IcsBundleImportTests(ArchiveTestCase):
    async def _bundle(self) -> bytes:
        await self.add_member("group:1", "100", "小明")
        await self.add_member("group:1", "200", "小红")
        return (await self.export_bytes("group:1", "all ics"))[1]

    def test_bundle_creates_the_members_it_carries(self) -> None:
        async def scenario() -> None:
            bundle = await self._bundle()
            summary = await self.service.import_archive(self.in_scope("group:2"), "x.zip", bundle)
            self.assertEqual(summary, "已导入 2 位成员的课表（新增 2，更新 0），共 2 个事件。")

            members = await self.store.get_scope_members("group:2")
            self.assertEqual({key: value["name"] for key, value in members.items()}, {"100": "小明", "200": "小红"})
            events = members["100"]["events"]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["SUMMARY"], "高等数学")
            self.assertIn("RDATE", events[0]["RAW_ICAL"])
            # The .ics bundle carries no day markers; those need the backup.
            self.assertEqual(members["100"]["_day_overrides"], {})

        self.run_async(scenario())

    def test_only_managers_import_archives(self) -> None:
        async def scenario() -> None:
            bundle = await self._bundle()
            denied = await self.service.import_archive(self.in_scope("group:2", manager=False), "x.zip", bundle)
            self.assertIn("需要管理员", denied)
            self.assertEqual(await self.store.get_scope_members("group:2"), {})

        self.run_async(scenario())

    def test_import_overwrites_events_but_keeps_the_current_name(self) -> None:
        async def scenario() -> None:
            bundle = await self._bundle()
            await self.add_member("group:2", "100", "小明")
            await self.service.edit(self.in_scope("group:2"), "update", person="100", member_name="高数课代表")
            summary = await self.service.import_archive(self.in_scope("group:2"), "x.zip", bundle)
            self.assertIn("新增 1，更新 1", summary)

            members = await self.store.get_scope_members("group:2")
            self.assertEqual(members["100"]["name"], "高数课代表")
            self.assertEqual(len(members["100"]["events"]), 1)

        self.run_async(scenario())

    def test_files_without_a_qq_number_are_reported_not_guessed(self) -> None:
        async def scenario() -> None:
            bundle = await self._bundle()
            with _open_zip(bundle) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            entries["notes.ics"] = entries["schedule200.ics"]
            tampered = backup._zip_bytes(list(entries.items()), backup.datetime(2026, 9, 21, 12, 0, 0))

            summary = await self.service.import_archive(self.in_scope("group:3"), "x.zip", tampered)
            self.assertIn("已导入 2 位成员", summary)
            self.assertIn("被忽略的文件：notes.ics（文件名里没有 QQ 号）", summary)
            members = await self.store.get_scope_members("group:3")
            self.assertEqual(set(members), {"100", "200"})

        self.run_async(scenario())

    def test_an_oversized_ics_entry_is_skipped_with_a_reason(self) -> None:
        async def scenario() -> None:
            big = SAMPLE_ICS.replace("END:VEVENT", "DESCRIPTION:" + "x" * (2 * 1024 * 1024) + "\r\nEND:VEVENT")
            bundle = backup._zip_bytes(
                [("schedule100.ics", SAMPLE_ICS.encode("utf-8")), ("schedule200.ics", big.encode("utf-8"))],
                backup.datetime(2026, 9, 21, 12, 0, 0),
            )
            summary = await self.service.import_archive(self.in_scope("group:1"), "x.zip", bundle)
            self.assertIn("已导入 1 位成员", summary)
            self.assertIn("schedule200.ics（超过 2 MiB）", summary)
            self.assertEqual(set(await self.store.get_scope_members("group:1")), {"100"})

        self.run_async(scenario())

    def test_a_lone_ics_imports_by_file_name(self) -> None:
        async def scenario() -> None:
            result = await self.service.import_ics(self.in_scope("group:2", "300"), SAMPLE_ICS, "schedule100.ics")
            self.assertEqual(result, "已保存 100(100) 的课程表，共 1 个事件。")
            members = await self.store.get_scope_members("group:2")
            self.assertEqual(members["100"]["name"], "100")
            self.assertNotIn("300", members)

        self.run_async(scenario())


class SingleIcsImportTests(ArchiveTestCase):
    def test_imports_for_the_sender(self) -> None:
        async def scenario() -> None:
            result = await self.service.import_ics(self.actor("200"), SAMPLE_ICS, "我的课表.ics")
            self.assertEqual(result, "已保存 小红(200) 的课程表，共 1 个事件。")
            info = await self.store.get_member("group:1", "200")
            self.assertEqual(info["name"], "小红")
            self.assertEqual(info["source_file"], "我的课表.ics")
            self.assertEqual(len(info["events"]), 1)

        self.run_async(scenario())

    def test_file_name_outranks_the_sender_for_managers_only(self) -> None:
        async def scenario() -> None:
            denied = await self.service.import_ics(self.actor("200"), SAMPLE_ICS, "schedule100.ics")
            self.assertIn("需要管理员", denied)
            private = await self.service.import_ics(self.actor("200", group=False), SAMPLE_ICS, "schedule100.ics")
            self.assertIn("私聊只能导入自己的课表", private)

            allowed = await self.service.import_ics(
                self.actor("200", manager=True, mentions=(("100", "小明同学"),)), SAMPLE_ICS, "schedule100.ics"
            )
            self.assertIn("小明同学(100)", allowed)
            self.assertIsNone(await self.store.get_member("group:1", "200"))
            # The uploader's own nickname is never written onto someone else.
            self.assertEqual((await self.store.get_member("group:1", "100"))["name"], "小明同学")

        self.run_async(scenario())

    def test_rejects_unusable_documents(self) -> None:
        async def scenario() -> None:
            self.assertIn("ICS 内容为空", await self.service.import_ics(self.event, "  "))
            self.assertIn(
                "没有 VEVENT", await self.service.import_ics(self.event, "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
            )
            self.assertIn("不是有效的 iCalendar", await self.service.import_ics(self.event, "not a calendar"))
            self.assertIsNone(await self.store.get_member("group:1", "100"))

        self.run_async(scenario())


class BackupArchiveTests(ArchiveTestCase):
    async def _backup(self, scope: str = "group:1") -> bytes:
        return (await self.export_bytes(scope, "all backup"))[1]

    async def _source_scope(self) -> None:
        await self.add_member("group:1", "100", "小明")
        await self.add_member("group:1", "200", "小红")
        await self.mark("group:1", "*", "2026-10-01", "holiday")
        await self.mark("group:1", "100", "2026-10-11", "shift", "2026-10-08")

    def test_backup_archive_mirrors_the_storage_layout(self) -> None:
        async def scenario() -> None:
            await self._source_scope()
            content = await self._backup()
            with _open_zip(content) as archive:
                self.assertEqual(
                    sorted(archive.namelist()),
                    ["README.txt", "day_overrides.json", "manifest.json", "members/schedule100.json", "members/schedule200.json"],
                )
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
                member = json.loads(archive.read("members/schedule100.json").decode("utf-8"))
                markers = json.loads(archive.read("day_overrides.json").decode("utf-8"))
            self.assertEqual(manifest["format"], backup.BACKUP_FORMAT)
            self.assertEqual(member["user_id"], "100")
            self.assertEqual(member["name"], "小明")
            self.assertEqual(member["info"]["source"], "ics")
            self.assertEqual(len(member["events"]), 1)
            self.assertEqual(member["events"][0]["SUMMARY"], "高等数学")
            self.assertEqual(
                [(row["user_id"], row["day"], row["kind"]) for row in markers],
                [("*", "2026-10-01", "holiday"), ("100", "2026-10-11", "shift")],
            )

        self.run_async(scenario())

    def test_restore_brings_back_events_names_and_markers(self) -> None:
        async def scenario() -> None:
            await self._source_scope()
            content = await self._backup()
            summary = await self.service.import_archive(self.in_scope("group:2"), "b.zip", content)
            self.assertIn("已导入 2 位成员的课表（新增 2，更新 0），共 2 个事件。", summary)
            self.assertIn("已还原 2 条休假/调休标记。", summary)

            members = await self.store.get_scope_members("group:2")
            self.assertEqual({key: value["name"] for key, value in members.items()}, {"100": "小明", "200": "小红"})
            event = members["100"]["events"][0]
            self.assertEqual(event["SUMMARY"], "高等数学")
            self.assertEqual(event["DTSTART"], "20260831T090000")
            self.assertEqual(event["RRULE"], "FREQ=WEEKLY;BYDAY=MO")
            self.assertIn("RDATE", event["RAW_ICAL"])
            self.assertEqual(
                {day: rule["kind"] for day, rule in members["100"]["_day_overrides"].items()},
                {"2026-10-01": "holiday", "2026-10-11": "shift"},
            )
            self.assertEqual(members["100"]["_day_overrides"]["2026-10-11"]["source_day"], "2026-10-08")

        self.run_async(scenario())

    def test_restore_matches_the_backup_for_the_members_it_carries(self) -> None:
        async def scenario() -> None:
            await self._source_scope()
            content = await self._backup()
            # The target already has markers the backup does not know about:
            # one for a member the backup carries, one for a member it does not.
            await self.add_member("group:2", "100", "小明")
            await self.mark("group:2", "100", "2026-12-25", "holiday")
            await self.mark("group:2", "999", "2026-12-25", "holiday")

            await self.service.import_archive(self.in_scope("group:2"), "b.zip", content)
            markers = await self.store.list_day_overrides("group:2")
            self.assertEqual(
                [(row["user_id"], row["day"]) for row in markers],
                [("*", "2026-10-01"), ("100", "2026-10-11"), ("999", "2026-12-25")],
            )

        self.run_async(scenario())

    def test_restore_keeps_the_current_name_and_rebuilds_derived_fields(self) -> None:
        async def scenario() -> None:
            await self._source_scope()
            content = await self._backup()
            await self.add_member("group:2", "100", "小明")
            await self.service.edit(self.in_scope("group:2"), "update", person="100", member_name="高数课代表")
            summary = await self.service.import_archive(self.in_scope("group:2"), "b.zip", content)
            self.assertIn("更新 1", summary)

            members = await self.store.get_scope_members("group:2")
            self.assertEqual(members["100"]["name"], "高数课代表")
            self.assertEqual(members["100"]["event_count"], 1)
            # The stored Chinese summary of the original is not written any more.
            self.assertNotIn("schedule", members["100"])
            # The rebuilt calendar keeps the base calendar of the original file
            # and still ends with a newline, exactly like a saved schedule.
            self.assertIn("VTIMEZONE", members["100"]["ics"])
            self.assertTrue(members["100"]["ics"].endswith("\r\n"))

        self.run_async(scenario())

    def test_a_member_without_courses_survives_a_backup(self) -> None:
        """An empty schedule is data too: a backup keeps the member row."""

        async def scenario() -> None:
            await self.add_member("group:1", "100", "小明")
            manager = self.in_scope("group:1")
            await self.service.edit(
                manager, "create", person="200", member_name="小红", course="临时",
                start_time="2026-09-01 08:00", end_time="2026-09-01 09:00",
            )
            await self.service.edit(manager, "delete", person="200", course_id=1)
            content = await self._backup()
            summary = await self.service.import_archive(self.in_scope("group:2"), "b.zip", content)
            self.assertIn("已导入 2 位成员的课表（新增 2，更新 0），共 1 个事件。", summary)

            members = await self.store.get_scope_members("group:2")
            self.assertEqual(members["200"]["name"], "小红")
            self.assertEqual(members["200"]["events"], [])
            self.assertTrue(members["200"]["ics"].startswith("BEGIN:VCALENDAR"))

            # The .ics bundle cannot carry a course-free member, so it reports
            # that file instead of creating a member it has nothing for.
            bundle = (await self.export_bytes("group:1", "all"))[1]
            summary = await self.service.import_archive(self.in_scope("group:3"), "a.zip", bundle)
            self.assertIn("已导入 1 位成员", summary)
            self.assertIn("schedule200.ics（ICS 中没有 VEVENT，未保存。）", summary)

        self.run_async(scenario())

    def test_restore_ignores_markers_of_unknown_kind(self) -> None:
        async def scenario() -> None:
            await self._source_scope()
            content = await self._backup()
            with _open_zip(content) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            entries["day_overrides.json"] = json.dumps(
                [
                    {"user_id": "100", "day": "2026-10-12", "kind": "junk"},
                    {"user_id": "100", "day": "2026-10-13", "kind": "holiday"},
                ]
            ).encode("utf-8")
            tampered = backup._zip_bytes(list(entries.items()), backup.datetime(2026, 9, 21, 12, 0, 0))

            summary = await self.service.import_archive(self.in_scope("group:2"), "b.zip", tampered)
            self.assertIn("已还原 1 条", summary)
            markers = await self.store.list_day_overrides("group:2")
            self.assertEqual(
                [(row["user_id"], row["day"], row["kind"]) for row in markers], [("100", "2026-10-13", "holiday")]
            )

        self.run_async(scenario())

    def test_a_backup_member_with_an_unreadable_rule_is_skipped(self) -> None:
        async def scenario() -> None:
            await self._source_scope()
            content = await self._backup()
            with _open_zip(content) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            record = json.loads(entries["members/schedule200.json"])
            record["events"][0].pop("RAW_ICAL", None)
            record["events"][0]["RRULE"] = "FREQ=;;;BYDAY=ZZ"
            entries["members/schedule200.json"] = json.dumps(record).encode("utf-8")
            tampered = backup._zip_bytes(list(entries.items()), backup.datetime(2026, 9, 21, 12, 0, 0))
            summary = await self.service.import_archive(self.in_scope("group:2"), "b.zip", tampered)
            self.assertIn("已导入 1 位成员", summary)
            self.assertIn("schedule200.json（课程“高等数学”的重复规则（RRULE）无法识别，未保存。）", summary)

        self.run_async(scenario())

    def test_a_backup_member_with_too_many_events_is_skipped(self) -> None:
        async def scenario() -> None:
            await self._source_scope()
            content = await self._backup()
            with _open_zip(content) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            record = json.loads(entries["members/schedule200.json"])
            record["events"] = record["events"] * 121
            entries["members/schedule200.json"] = json.dumps(record).encode("utf-8")
            tampered = backup._zip_bytes(list(entries.items()), backup.datetime(2026, 9, 21, 12, 0, 0))
            summary = await self.service.import_archive(self.in_scope("group:2"), "b.zip", tampered)
            self.assertIn("已导入 1 位成员", summary)
            self.assertIn("VEVENT 数量超过上限 120", summary)

        self.run_async(scenario())


class ArchiveRejectionTests(ArchiveTestCase):
    def import_zip(self, content: bytes) -> str:
        return self.run_async(self.service.import_archive(self.in_scope("group:1"), "x.zip", content))

    def test_a_document_that_is_not_a_zip_is_rejected(self) -> None:
        self.assertIn("不是有效的 .zip", self.import_zip(b"hello"))
        self.assertIn("是空的", self.import_zip(b""))

    def test_a_zip_without_a_manifest_or_ics_is_rejected(self) -> None:
        content = backup._zip_bytes([("notes.txt", b"hello")], backup.datetime(2026, 9, 21, 12, 0, 0))
        self.assertIn("没有 manifest.json", self.import_zip(content))

    def test_a_damaged_manifest_falls_back_to_the_file_names(self) -> None:
        content = backup._zip_bytes(
            [("manifest.json", b"{not json"), ("schedule100.ics", SAMPLE_ICS.encode("utf-8"))],
            backup.datetime(2026, 9, 21, 12, 0, 0),
        )
        self.assertIn("已导入 1 位成员", self.import_zip(content))
        members = self.run_async(self.store.get_scope_members("group:1"))
        # Without a manifest there is no name for the member.
        self.assertEqual(members["100"]["name"], "100")

    def test_too_many_entries_are_rejected(self) -> None:
        content = backup._zip_bytes(
            [(f"f{index}.txt", b"x") for index in range(4)], backup.datetime(2026, 9, 21, 12, 0, 0)
        )
        with mock.patch.object(backup, "MAX_ARCHIVE_ENTRIES", 2):
            self.assertIn("文件过多", self.import_zip(content))

    def test_an_archive_that_unpacks_too_large_is_rejected(self) -> None:
        content = backup._zip_bytes([("schedule100.ics", b"x" * 4096)], backup.datetime(2026, 9, 21, 12, 0, 0))
        with mock.patch.object(backup, "MAX_ARCHIVE_UNPACKED_BYTES", 1024):
            self.assertIn("解压后", self.import_zip(content))
        with mock.patch.object(backup, "MAX_ARCHIVE_BYTES", 16):
            self.assertIn("压缩包超过", self.import_zip(content))

    def test_an_archive_whose_members_all_fail_reports_why(self) -> None:
        content = backup._zip_bytes(
            [
                ("manifest.json", json.dumps({"format": "course-schedule-backup"}).encode()),
                ("members/schedule100.json", b"{not json"),
            ],
            backup.datetime(2026, 9, 21, 12, 0, 0),
        )
        self.assertIn("没有可导入的成员记录", self.import_zip(content))

    def test_entry_names_never_reach_the_disk(self) -> None:
        # A zip-slip name is only a dictionary key: nothing is written under it.
        content = backup._zip_bytes(
            [("../../evil/schedule100.ics", SAMPLE_ICS.encode("utf-8")), ("/abs/x.ics", b"x")],
            backup.datetime(2026, 9, 21, 12, 0, 0),
        )
        result = self.import_zip(content)
        self.assertIn("已导入 1 位成员", result)
        self.assertFalse(any(self.service.paths.root.parent.glob("evil")))

    def test_a_lying_entry_size_cannot_unpack_more_than_declared(self) -> None:
        payload = b"A" * 200_000
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("schedule100.ics", payload)
        raw = bytearray(buffer.getvalue())
        # Shrink the declared uncompressed size in the central directory and the
        # local header: zipfile then refuses to hand out more than that.
        for marker, offset in ((b"PK\x01\x02", 24), (b"PK\x03\x04", 22)):
            position = raw.find(marker)
            raw[position + offset:position + offset + 4] = (10).to_bytes(4, "little")
        self.assertIn("压缩包已损坏", self.import_zip(bytes(raw)))


if __name__ == "__main__":
    unittest.main()
