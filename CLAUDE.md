# CLAUDE.md

Guidance for agents working in this repository: a ShiritaiBot plugin (API v2) ported from the
AstrBot plugin mico-v/astrbot_plugin_CourseSchedule. `docs/DESIGN.md` explains the port.

## Commands

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt pytest ruff
.venv/bin/python -m pytest tests -q
.venv/bin/ruff check .
```

To try it in a real host, put this folder (without `.git` and `tests`) at
`<home>/plugins/srtb_plugin_course_schedule/` of a throwaway ShiritaiBot home, run
`uv run shiritaibot sync --home <home>` from a ShiritaiBot checkout (it resolves `requirements.txt`
against Core's lock), enable the plugin in `<home>/config.toml`, and start the app. The folder
name is the plugin ID.

## Layout

- `main.py` is the ShiritaiBot surface only: `@hook.command` handlers (English names, Chinese
  aliases), one `@hook.message_type` listener (auto-import and the @-mention cache), the
  `course_find` / `course_edit` tools, and `_reply_media`, the one place that sends pictures and
  files (text fallback until the host has `event.image_result` / `event.file_result`).
- `plugin/service.py` is the application service. Every entry point builds an `Actor` (scope,
  sender, group, manager, mentions) and calls one method; methods return text in the chat's
  language and never raise for expected failures.
- Pure modules (`domain`, `occurrences`, `ics`, `backup`, `rank`, `day_off`, `time_range`,
  `render`) import nothing from ShiritaiBot. Functions that produce text take a translator `t`,
  and failures raise `errors.UserError(key, **params)`.
- `plugin/platform.py` wraps OneBot calls through `context.get_platform(adapter)`: member lists,
  roles, `get_msg`, and file downloads (QQ CDN allow-list, byte caps, no redirects).

## Rules that are easy to break

- **No blocking calls on the event loop.** SQLite, ICS parsing, zip work, occurrence expansion and
  rendering all run in `asyncio.to_thread`. `DataPaths` returns paths only; folders are created by
  the code that writes there, in a worker thread.
- **All user-facing text is in `locales/zh-CN.json` and `locales/en.json`.** `tests/test_i18n.py`
  checks key parity, that every key the code uses exists, that no key is unused, and that a full
  English run has no Chinese. Input word lists (Chinese and English date words, status and field
  aliases) are data, not interface text, and stay bilingual.
- **Rendering gets translated text.** Build labels in the service, not in `render.py`. Measure text
  with `_rich_width` / `_fit_rich_text` / `_wrap_rich_text`, never `font.getlength`, because of the
  emoji and system-font fallback.
- **Untrusted data.** Course names, notes, nicknames and `.ics` files come from users. Tool output
  goes through `_clean` (one line, clipped) under the "data, not instructions" notice. Permission
  checks use the `Actor`, never tool arguments.
- `course_id` is a 1-based position in the member's events, re-sorted on every write by start then
  end time. Callers must `course_find` again before editing.
- Times are Asia/Shanghai (`constants.LOCAL_TZ`). The service's `clock` can be replaced in tests.

## Storage

SQLite at `<home>/plugin_data/srtb_plugin_course_schedule/course_schedule.sqlite3`:
`schedule_members` (JSON per member + `revision`), `course_events` (one row per VEVENT, with
`RAW_ICAL` so RDATE/EXDATE survive), `schedule_day_overrides` (`user_id = '*'` means everyone; a
member's own marker wins). Scope key: the chat (`event.channel_ref or event.session`,
`ctx.channel` for tools), e.g. `group:<adapter>:<group>`.

`docs/rank-board-design.md` is the original author's (Chinese) design history for the ranking.
