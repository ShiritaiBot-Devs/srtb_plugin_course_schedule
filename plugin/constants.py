from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

PLUGIN_ID = "srtb_plugin_course_schedule"
PLUGIN_DIR = Path(__file__).resolve().parents[1]
FONT_DIR = PLUGIN_DIR / "assets" / "fonts"
LOCALE_DIR = PLUGIN_DIR / "locales"
MAX_ICS_BYTES = 2 * 1024 * 1024
MAX_EVENTS_PER_FILE = 120
LOCAL_TZ = ZoneInfo("Asia/Shanghai")

# Limits for import/export archives: the uploaded zip itself, the bytes it may
# unpack to (a small zip can expand a lot) and how many files it may contain.
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_UNPACKED_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 500

# Text fields of one course, as the original WebUI and edit tool enforced them.
MAX_COURSE_CHARS = 200
MAX_LOCATION_CHARS = 200
MAX_DESCRIPTION_CHARS = 2000
MAX_RRULE_CHARS = 500
MAX_NAME_CHARS = 200

# Recurrences: classes repeat daily at most, and one event never expands to
# more than this many occurrences in one window (a FREQ=SECONDLY rule once took
# 460 MB for a one-week ranking).
ALLOWED_FREQUENCIES = frozenset({"DAILY", "WEEKLY", "MONTHLY", "YEARLY"})
MAX_OCCURRENCES_PER_EVENT = 1000
MAX_FIND_RANGE_DAYS = 366

# Day-off and make-up-day markers.
DAY_OVERRIDE_HOLIDAY = "holiday"
DAY_OVERRIDE_SHIFT = "shift"
# Stored in the marker's user_id column to mean "every member of the scope",
# so members that register later inherit the marker too.
DAY_OVERRIDE_ALL = "*"
MAX_DAY_OVERRIDES_PER_SCOPE = 1000
MAX_DAY_OVERRIDE_RANGE_DAYS = 180
MAX_DAY_OVERRIDE_SPAN_DAYS = 366
