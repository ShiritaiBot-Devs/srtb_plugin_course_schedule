"""Folders under the plugin's data directory (``self.data_dir`` in ShiritaiBot)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

# A generated export is only needed until it has been sent; older files are
# leftovers from a failed send.
EXPORT_MAX_AGE_SECONDS = 60 * 60


@dataclass(frozen=True)
class DataPaths:
    """Every file the plugin writes lives below ``root``."""

    root: Path

    # Paths only: the code that writes there (always in a worker thread) creates
    # the folders, so nothing here touches the disk from the event loop.

    @property
    def database(self) -> Path:
        return self.root / "course_schedule.sqlite3"

    @property
    def images(self) -> Path:
        return self.root / "images"

    @property
    def avatars(self) -> Path:
        return self.root / "avatars"

    @property
    def exports(self) -> Path:
        return self.root / "exports"


def write_export_file(paths: DataPaths, filename: str, content: bytes) -> Path:
    """Write one export and return its path (blocking; run it in a thread).

    The name is reduced to its final component so a caller-supplied name can
    never escape the export folder.
    """
    directory = paths.exports
    directory.mkdir(parents=True, exist_ok=True)
    _prune(directory, EXPORT_MAX_AGE_SECONDS)
    path = directory / Path(str(filename or "export.bin")).name
    path.write_bytes(content)
    return path


def _prune(directory: Path, max_age: float) -> None:
    now = time.time()
    try:
        for item in directory.iterdir():
            if item.is_file() and now - item.stat().st_mtime > max_age:
                item.unlink(missing_ok=True)
    except OSError:
        pass
