"""Finding an importable file in OneBot segments, and downloading it safely."""

from __future__ import annotations

import asyncio
import base64
import unittest

import httpx
from _plugin_loader import load_plugin_module

PACKAGE = "course_schedule_message_test_plugin"
message_files = load_plugin_module(PACKAGE, "message_files")
platform_module = load_plugin_module(PACKAGE, "platform")
errors = load_plugin_module(PACKAGE, "errors")
constants = load_plugin_module(PACKAGE, "constants")

ICS = b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"


def file_segment(name: str, **data) -> dict:
    return {"type": "file", "data": {"name": name, **data}}


class FindUploadTests(unittest.TestCase):
    def test_finds_ics_and_zip_file_segments(self) -> None:
        upload = message_files.find_upload([{"type": "text", "data": {"text": "hi"}}, file_segment("Fall.ICS", file_id="f1")])
        self.assertEqual((upload.kind, upload.name, upload.data["file_id"]), ("ics", "Fall.ICS", "f1"))
        self.assertEqual(upload.max_bytes, constants.MAX_ICS_BYTES)
        archive = message_files.find_upload([file_segment("backup.zip")])
        self.assertEqual((archive.kind, archive.max_bytes), ("zip", constants.MAX_ARCHIVE_BYTES))

    def test_ignores_other_files_and_keeps_only_the_base_name(self) -> None:
        self.assertIsNone(message_files.find_upload([file_segment("notes.txt")]))
        self.assertIsNone(message_files.find_upload("not a list"))
        upload = message_files.find_upload([file_segment("..\\..\\x/schedule100.ics")])
        self.assertEqual(upload.name, "schedule100.ics")

    def test_pasted_ics_text_is_an_upload_too(self) -> None:
        upload = message_files.find_upload([], "  BEGIN:VCALENDAR\nEND:VCALENDAR  ")
        self.assertEqual((upload.kind, upload.text), ("text", "BEGIN:VCALENDAR\nEND:VCALENDAR"))
        self.assertIsNone(message_files.find_upload([], "just chatting"))

    def test_decode_rejects_non_calendars_bad_encodings_and_oversize(self) -> None:
        self.assertEqual(message_files.decode_ics("﻿".encode() + ICS), ICS.decode().strip())
        self.assertIsNone(message_files.decode_ics(b"\xff\xfe\x00"))
        self.assertIsNone(message_files.decode_ics(b"hello"))
        self.assertIsNone(message_files.decode_ics(ICS + b" " * constants.MAX_ICS_BYTES))

    def test_reply_id(self) -> None:
        self.assertEqual(message_files.reply_id([{"type": "reply", "data": {"id": "42"}}]), "42")
        self.assertEqual(message_files.reply_id([]), "")


class FakeOneBot:
    def __init__(self, responses: dict):
        self.responses = responses
        self.calls: list[tuple[str, dict]] = []
        self.self_id = "999"

    async def call(self, action: str, params: dict):
        self.calls.append((action, params))
        result = self.responses.get(action)
        if isinstance(result, Exception):
            raise result
        return result


class DownloadTests(unittest.TestCase):
    def make(self, responses: dict, fetched: dict[str, bytes] | None = None):
        bot = FakeOneBot(responses)
        qq = platform_module.QQPlatform(lambda adapter: bot if adapter == "qq" else None)
        fetched = fetched or {}
        requested: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requested.append(str(request.url))
            body = fetched.get(str(request.url))
            return httpx.Response(200, content=body) if body is not None else httpx.Response(404)

        qq._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
        return qq, bot, requested

    def run_download(self, qq, data: dict, group_id: str = "1", max_bytes: int = 1024):
        async def go():
            try:
                return await qq.download("qq", group_id, data, max_bytes)
            finally:
                await qq.close()

        return asyncio.run(go())

    def test_a_qq_cdn_url_is_fetched_directly(self) -> None:
        url = "https://multimedia.nt.qq.com.cn/download?id=1"
        qq, bot, requested = self.make({}, {url: ICS})
        self.assertEqual(self.run_download(qq, {"url": url}), ICS)
        self.assertEqual(bot.calls, [])
        self.assertEqual(requested, [url])

    def test_other_hosts_are_never_fetched(self) -> None:
        evil = "https://evil.example/x.ics"
        qq, bot, requested = self.make(
            {"get_group_file_url": {"url": "http://qq.com/plain-http"}, "get_file": {"url": evil}}, {evil: ICS}
        )
        with self.assertRaises(errors.UserError) as caught:
            self.run_download(qq, {"url": evil, "file_id": "f1", "busid": 102})
        self.assertEqual(caught.exception.key, "import.downloadFailed")
        self.assertEqual(requested, [])
        self.assertEqual(bot.calls[0], ("get_group_file_url", {"file_id": "f1", "group_id": 1, "busid": 102}))

    def test_private_files_use_the_private_url_then_get_file_base64(self) -> None:
        qq, bot, _requested = self.make(
            {"get_private_file_url": RuntimeError("unsupported"), "get_file": {"base64": base64.b64encode(ICS).decode()}}
        )
        self.assertEqual(self.run_download(qq, {"file_id": "f2"}, group_id=""), ICS)
        self.assertEqual([action for action, _ in bot.calls], ["get_private_file_url", "get_file"])

    def test_size_caps(self) -> None:
        qq, bot, _ = self.make({})
        with self.assertRaises(errors.UserError) as caught:
            self.run_download(qq, {"file_id": "f", "file_size": 4096})
        self.assertEqual(caught.exception.key, "import.fileTooLarge")
        self.assertEqual(bot.calls, [])

        url = "https://qpic.cn/big"
        qq, _bot, _ = self.make({}, {url: b"x" * 2048})
        with self.assertRaises(errors.UserError) as caught:
            self.run_download(qq, {"url": url})
        self.assertEqual(caught.exception.key, "import.fileTooLarge")

        qq, _bot, _ = self.make({"get_group_file_url": {}, "get_file": {"base64": base64.b64encode(b"x" * 2048).decode()}})
        with self.assertRaises(errors.UserError) as caught:
            self.run_download(qq, {"file_id": "f"})
        self.assertEqual(caught.exception.key, "import.fileTooLarge")

    def test_no_platform(self) -> None:
        qq = platform_module.QQPlatform(lambda adapter: None)
        with self.assertRaises(errors.UserError) as caught:
            asyncio.run(qq.download("gone", "1", {"file_id": "f"}, 1024))
        self.assertEqual(caught.exception.key, "platform.unavailable")

    def test_url_allow_list(self) -> None:
        allowed = platform_module.qq_download_url
        self.assertTrue(allowed("https://gchat.qpic.cn/x"))
        self.assertTrue(allowed("https://qq.com/x"))
        for url in ("http://qq.com/x", "https://qq.com.evil.cn/x", "https://user:pw@qq.com/x", "file:///etc/passwd", ""):
            self.assertFalse(allowed(url), url)


class ScopeTests(unittest.TestCase):
    def test_parse_scope(self) -> None:
        self.assertEqual(platform_module.parse_scope("group:qq-main:123"), ("group", "qq-main", "123"))
        self.assertEqual(platform_module.parse_scope("private:qq:10001"), ("private", "qq", "10001"))
        self.assertEqual(platform_module.parse_scope("web:abc"), ("web", "", ""))
        self.assertEqual(platform_module.parse_scope("group:1"), ("group", "", ""))


if __name__ == "__main__":
    unittest.main()
