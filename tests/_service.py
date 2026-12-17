"""A service on a throwaway store, plus actors, for the service-level tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from _plugin_loader import load_plugin_module, make_t

NAMES = {"100": "小明", "200": "小红", "300": "小刚"}


class ServiceCase(unittest.TestCase):
    """Subclasses set ``package`` (unique per file) and may set ``locale``."""

    package = "course_schedule_service_case"
    locale = "zh-CN"
    scope = "group:1"

    def setUp(self) -> None:
        self.service_module = load_plugin_module(self.package, "service")
        self.store_module = load_plugin_module(self.package, "sqlite_store")
        self.files_module = load_plugin_module(self.package, "files")
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.settings = {"fetch_avatars": False}
        self.service = self.service_module.CourseScheduleService(
            self.store_module.SQLiteScheduleStore(root / "schedule.sqlite3"),
            make_t(self.locale),
            self.files_module.DataPaths(root),
            settings=lambda: self.settings,
        )
        self.store = self.service.store
        self.event = self.actor("100")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def actor(
        self,
        sender: str = "100",
        *,
        group: bool = True,
        manager: bool = False,
        mentions: tuple[tuple[str, str], ...] = (),
        scope: str | None = None,
        name: str | None = None,
    ):
        return self.service_module.Actor(
            scope=scope or (self.scope if group else f"private:{sender}"),
            sender_id=sender,
            sender_name=NAMES.get(sender, sender) if name is None else name,
            is_group=group,
            is_manager=manager,
            mentions=mentions,
        )
