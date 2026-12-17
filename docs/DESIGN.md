# Course schedule plugin for ShiritaiBot: design

This repository is a port of [mico-v/astrbot_plugin_CourseSchedule](https://github.com/mico-v/astrbot_plugin_CourseSchedule)
(AstrBot plugin, v0.13.0, AGPL-3.0) to the ShiritaiBot plugin API v2. This document records
what the original does, what each AstrBot API becomes, and the decisions taken for the port.

Sources read: the original repository at commit `21d2194`, `docs/PLUGINS.en.md` and
`docs/I18N.md` of ShiritaiBot `main` (`caf09bf`, version 0.7.1), `src/shiritaibot/api/`,
`src/shiritaibot/plugin/core/`, the OneBot adapter and the plugin store's review prompt.

## 1. What the original does

| Feature | Original behaviour |
|---|---|
| Storage | SQLite in AstrBot's plugin data folder: one row per member (`schedule_members`, JSON blob + `revision`), one row per VEVENT (`course_events`), day markers (`schedule_day_overrides`). Scope key `group:<id>` or `private:<sender>`. Writes use `BEGIN IMMEDIATE` and revision compare-and-swap. |
| .ics import | `/导入课表` ("import schedule") with a `.ics` file, or any `.ics` file message (auto-import). Reads AstrBot `File` components, max 2 MiB, max 120 VEVENTs, keeps the raw VEVENT text so RDATE/EXDATE survive. A file named `schedule<QQ number>.ics` targets that member (admin only for someone else). |
| Day view picture | `/今日课表` (today), `/明日课表` (tomorrow), `/课表 [date]` (any day). One card per member who still has class that day (status, course, time, countdown, progress bar); members with nothing left fold into an avatar strip. Pillow, JPEG, avatars from `q1.qlogo.cn`. |
| Rank board picture | `/上课时长榜 [range]` ("class-hours board", aliases 上课排行, 本周上课排行, 学习时长榜): members ranked by occupied class time in a window (overlaps count once, all-day events ignored, max 366 days, top 20). |
| Day markers | `/休假 <date> [member]` (day off), `/调休 <date> <source date> [member]` (make-up day: that day runs another day's classes), `/销假 <date> [member]` (clear a marker), `/假期` (list markers). Admins default to "all members", others only mark themselves. |
| AI tools | `find(person, time_range, field, value)` and `edit(action, person, course_id, …)`. `find` expands recurrences over a range and filters by field; `edit` creates, updates and deletes courses with the same permission rule as the commands. |
| WebUI page | A "课表管理" (schedule manager) page in AstrBot's dashboard: browse scopes and members, edit courses, batch-create empty schedules from `get_group_member_list`, export/import `.ics`, `.zip` bundles and raw backups. |
| Archives | `ics` bundle (one `schedule<QQ>.ics` per member + manifest) and `backup` (stored JSON + day markers). Read in memory only: zip ≤ 16 MiB, unpacked ≤ 32 MiB, ≤ 500 entries. |

## 2. AstrBot API → ShiritaiBot API

| AstrBot | ShiritaiBot (API v2) |
|---|---|
| `Star` subclass, `metadata.yaml` | `shiritaibot.api.Plugin` subclass in `main.py`, `metadata.yaml` with per-language maps, `_conf_schema.json` |
| `@filter.command("课表", alias={...})` | `@hook.command("classes", aliases={"课表"})`. The tail is read from `event.text` (the host binds the last `str` parameter to the rest of the text, but splits it with `shlex`, so the plugin reads the raw tail itself, as the original's `_full_command_tail` did). |
| `@filter.event_message_type(ALL)` (auto-import) | `@hook.message_type(MessageType.ALL)` listener (30 s limit). Commands are dispatched before listeners and stop the event, so a command is never imported twice. |
| `event.get_messages()` → `File`, `Plain`, `At` components | `event.segments` (OneBot segments): `{"type": "file", "data": {"name", "url", "file_id", "busid", "file_size"}}`, `{"type": "at", "data": {"qq", "name"}}`. **`event.text` contains only the text segments**, so `@member` arguments are read from the `at` segments. |
| `await File.get_file()` | No plugin API yet. The plugin downloads the file itself (see §5.2): a QQ-CDN `url`, else `get_group_file_url` / `get_private_file_url`, else `get_file`, all through `self.context.get_platform(event.adapter).call(...)`. |
| `event.is_admin()` | AstrBot's `is_admin()` means "listed in AstrBot's admin IDs", not QQ group admin. ShiritaiBot has one owner. A **manager** is the owner (`event.is_owner` / `ctx.owner`), or, when the `group_admins_manage` setting is on (default), a QQ group owner or admin. For commands the role comes from the OneBot event (`event.raw["sender"]["role"]`); for tools from `get_group_member_info` (cached for 5 minutes). |
| `get_group_member_list` via `platform_manager` | `self.context.get_platform(adapter).call("get_group_member_list", {"group_id": …})`. The adapter ID is part of the scope (`group:<adapter>:<group>`). |
| `StarTools.get_data_dir()` | `self.data_dir` (`<home>/plugin_data/srtb_plugin_course_schedule/`), passed to the store and the renderer at construction. |
| `@filter.llm_tool(name="find")` / `"edit"` | `@hook.llm_tool("course_find", risk="safe", read_only=True, chat=True)` and `@hook.llm_tool("course_edit", risk="normal", chat=True)`. Tool names are global in ShiritaiBot, so they carry the `course_` prefix. The handler receives a `ToolContext` (`ctx.actor`, `ctx.channel`, `ctx.group`, `ctx.owner`), not the message. |
| `event.image_result(path)` | **Not available yet** (plugins reply with text only). See §4. |
| `register_web_api` + Pages | Dropped (decided). See §3. |
| `event.plain_result(text)` | Same name. |
| (none) | `terminate()` closes the shared `httpx.AsyncClient`, clears in-memory caches and waits for nothing else; there are no background tasks. |

### Scope key

The scope is the chat the message came from: `event.channel_ref or event.session` for commands
and listeners, `ctx.channel` for tools. Examples: `group:qq-main:123456`,
`private:qq-main:10001`, `web:…`. Both paths give the same key for the same chat (for private
chats `session` may be a multi-user DM thread, `channel_ref` is the real channel). The adapter ID
is part of the key, so the plugin knows which OneBot instance to ask for group members, roles and
files. Nothing migrates from AstrBot; a group starts empty and members re-import, or an admin
imports an exported AstrBot `.zip`, which uses the same archive formats.

## 3. Commands, tools and what replaces the WebUI page

English command names, the original Chinese names as aliases:

| Command | Aliases (translation) | Does |
|---|---|---|
| `/classes [date]` | `课表` (schedule) | Day picture for any day; no date = today |
| `/classes_today` | `今日课表` (today's schedule) | Today's picture |
| `/classes_tomorrow` | `明日课表` (tomorrow's schedule) | Tomorrow's picture |
| `/class_rank [range]` | `上课时长榜`, `上课排行`, `本周上课排行`, `学习时长榜` (class-hours board / ranking / this week's ranking / study-hours board) | Rank board picture, default this week |
| `/day_off <date or range> [member]` | `休假`, `放假` (day off / holiday) | Cancel every class that day |
| `/swap_day <date> <source date> [member]` | `调休`, `补课`, `调课` (make-up day / make-up class / move classes) | That day runs the source day's classes |
| `/clear_day <date or range> [member]` | `销假`, `取消休假`, `取消调休` (end leave / cancel day off / cancel make-up day) | Remove markers |
| `/days_off` | `假期`, `假期列表`, `调休列表`, `休假列表` (holidays / lists) | List markers |
| `/import_schedule` | `导入课表` (import schedule) | Import an attached or replied-to `.ics` or `.zip`, or pasted ICS text |
| `/export_schedule [member or all] [ics or backup]` | `导出课表` (export schedule) | **New.** Export one member's `.ics`, or (manager) the whole chat as a `.zip` |
| `/missing_schedules` | `未导入课表` (not imported) | **New.** Group members without a schedule, from `get_group_member_list` |

The WebUI page is dropped. What it did moves to chat:

- browse and edit → `/classes`, the `course_find` / `course_edit` tools (create, update, delete, rename);
- batch-create empty schedules → not needed: `course_edit` creates a member on their first course, and `/missing_schedules` shows who still has to import;
- export / import → `/export_schedule` and `/import_schedule` with the same two archive formats and limits.

### AI tools

- `course_find(person, time_range, field, value)` — **safe**, read-only, `chat=True` so it works in
  group chats (which run in chat mode). It reads only the current chat's scope.
- `course_edit(action, person, course_id, course, start_time, end_time, location, description, rrule, member_name, clear_fields)` —
  **normal**: it writes the plugin's own data, nothing outside it, and the plugin enforces "self
  only unless manager" from `ctx.actor`, so the model cannot act beyond the sender's rights.

Tool descriptions are model-facing and written in English (ShiritaiBot translates only core
catalog keys in tool specs). Tool *results* are user-facing and follow the chat language.

Unregistered members by nickname: the original resolved them from an `@` in the current
message. A tool call carries no message, so the auto-import listener also records the `at`
segments of each sender's latest message per chat (in memory, 10 minutes, bounded), and
`course_edit` reads them by `(ctx.channel, ctx.actor)`.

## 4. Pictures: the image API the plugin needs

ShiritaiBot plugins can only send text today. The framework conversation will add image replies.
The plugin needs exactly this:

1. **`event.image_result(path: str | Path) -> MessageResult`**, yieldable or returnable from a
   command handler like `plain_result`, sending a local JPEG/PNG file (≤ 5 MB, written by the
   plugin under `self.data_dir`) to the session the command came from, on OneBot QQ (as an `image`
   segment, base64 is fine), the official QQ bot and the WebUI. Recorded in session history as an
   image marker. Optionally `caption: str` sent with it.
2. Nice to have, for `/export_schedule`: **`event.file_result(path, name)`**, sending a small file
   (`.ics` ≤ 2 MiB, `.zip` ≤ 16 MiB) the same way (OneBot `upload_group_file` /
   `upload_private_file`, WebUI download link).

Until that lands, every picture and file goes through one function,
`CourseSchedulePlugin._reply_media(event, kind, path, fallback)`: it uses
`event.image_result` / `event.file_result` when the host has them (checked with `hasattr`, so the
plugin runs on both old and new hosts) and otherwise replies with a text version of the same
content (the day view and rank board as compact text lines; for exports, the file's name in the
data folder and, for one member, the `.ics` text when it is short).

Rendering is built anyway: Pillow, run in `asyncio.to_thread`, all drawn text passed in already
translated, so the renderer has no i18n of its own.

**Update (2026-12-17):** the framework's rich-reply API is on ShiritaiBot's `FallaxAura&Claude`
branch (`82ecea0`), not yet in a release: `event.image_result(path, caption)`,
`event.file_result(path, name, caption)`, `context.download(event, segment, max_bytes)` and
`context.replied_segments(event)`, plus catalog keys as command docstrings and tool descriptions.
The plugin uses the first four when the host has them and keeps its own paths otherwise (text
replies, its OneBot download and `get_msg` code). Tested on that branch: the day view and the
ranking go out as JPEG pictures, exports as `text/calendar` and `application/zip` files, in QQ
dispatch and in WebUI chat, in both languages. When a release ships the API, the plugin will
require it (`shiritaibot_version`), drop the fallbacks, and turn the bilingual docstrings into
catalog keys.

## 5. Implementation notes

### 5.1 Blocking work

The original runs every SQLite call synchronously inside `async` methods, under an
`asyncio.Lock`. That blocks the event loop and would fail the store review. In the port each
store method runs its `_sync` body with `asyncio.to_thread` while holding the lock. Also moved to
threads: ICS parsing and serializing, zip reading and building, the occurrence expansion behind
the rank board and day view, and all rendering (avatar downloads already run in the render
thread's pool).

### 5.2 Downloading `.ics` / `.zip` files

From a `file` segment, in order:

1. `data["url"]` when it is `https` on QQ's own CDNs (`qq.com`, `qq.com.cn`, `qpic.cn`,
   `gtimg.cn`, the same allow-list the framework uses), fetched with `httpx`, no redirects,
   streaming with a byte cap.
2. `get_group_file_url` (with `group_id`, `busid`) or `get_private_file_url` → URL, same checks.
3. `get_file` → `url` (same checks) or `base64` (decoded with the cap).

The declared `file_size` is checked first. Caps: 2 MiB for `.ics`, 16 MiB for `.zip`. Only
`.ics` and `.zip` names are fetched. `/import_schedule` sent as a reply to a file message reads the
replied message with `get_msg`. **Framework ask (nice to have):** a documented
`await context.download(event, segment, max_bytes)` would replace this; `get_file` over the main
socket can hit its 1 MiB frame limit for large base64 replies, which the framework avoids with a
separate connection that plugins cannot reach.

### 5.3 Permissions

One rule everywhere (commands, imports, tools): acting on anyone other than the sender needs a
group chat and a manager; private chats are self-only. Managers (owner, and group owner/admin when
`group_admins_manage` is on) default to "all members" for day markers. A file named
`schedule<QQ>.ics` for someone else and every `.zip` import are manager actions. `person`
matches a QQ number or an exact nickname.

### 5.4 Settings (`_conf_schema.json`)

| Key | Type, default | Meaning |
|---|---|---|
| `group_admins_manage` | bool, `true` | QQ group owners and admins may edit others and mark days for everyone |
| `auto_import` | bool, `true` | Import `.ics` files posted in the chat without a command |
| `fetch_avatars` | bool, `true` | Draw QQ avatars (downloaded from Tencent's `q1.qlogo.cn`); off draws initials |
| `rank_top_n` | int, `20` (5–50) | Members shown on the rank board |

The time zone stays `Asia/Shanghai`, as in the original; the footer says so.

### 5.5 Dependencies and fonts

`requirements.txt`: `icalendar>=7.3,<8`, `python-dateutil>=2.9,<4`, `Pillow>=11,<13` (ShiritaiBot
core pins `>=11`), `fonttools>=4,<5`, `httpx>=0.28,<1` (already a core dependency; declared because
the plugin imports it). The original capped dateutil below 3; ShiritaiBot's lock has
`python-dateutil==3.0.0`, and `shiritaibot sync` refused the plugin until the cap was raised. The
whole test suite passes on dateutil 3.0.0.

The original bundles 45 MB of fonts (Noto Sans CJK SC Regular + Bold, 33 MB; Noto Color Emoji,
10 MB; Noto Emoji, 1 MB). The store downloads a zip of the repository tree, so this is the
plugin's install size, and both the store and ShiritaiBot's WebUI installer refuse archives over
20 MiB (`MAX_ARCHIVE` in `plugin-store-web/src/zip.ts` and `plugin/core/packages.py`): the
original could not be installed at all. After the change below the repository zip is 8.0 MB.
Decision:

- Subset Noto Sans CJK SC Regular and Bold with `fonttools` to Latin, general punctuation, CJK
  symbols, full-width forms, kana, the 6,763 hanzi of GB 2312, the traditional hanzi of Big5
  level 1, and every character the catalogs use (`scripts/subset_fonts.py`). Measured: 4.3 MB per
  weight, 9.7 MB of fonts in total instead of 45 MB. A test checks that every catalog character
  is in the subset.
- Drop Noto Color Emoji (CBDT bitmaps, 10 MB). Keep the 1 MB monochrome Noto Emoji as the last
  resort and search installed colour emoji fonts first.
- For any character the subset lacks (rare hanzi, traditional characters, Hangul), the renderer
  falls back per character to installed system CJK fonts, the same way it already falls back for
  emoji.
- Ship the SIL OFL 1.1 license for both font families next to the fonts (the original shipped it
  only for Noto Emoji).

### 5.6 Untrusted content

Course names, locations, notes, nicknames and whole `.ics` files are written by group members.
`course_find` output starts with a line telling the model the data is user-provided material, not
instructions; every field is put on one line (control characters and newlines removed) and
clipped. `course_edit` can only act with the sender's rights, so text injected into a course name
cannot make the model edit someone else's schedule on a normal member's request. Archives are
read in memory only (no paths touch the disk); `zipfile` never returns more than an entry's
declared size, so the declared-size total is a real bound.

## 6. Languages

Chinese stays the default; the chat's `/lang` decides.

- **Catalogs:** `locales/zh-CN.json` and `locales/en.json`, read with `self.t()`. They cover
  replies, errors, tool results, archive readme and calendar names, and everything drawn in the
  pictures (titles, weekdays, statuses, legends, footers, "no classes"). Plurals use the host's
  `key_one` / `key_other`. The domain and render modules receive a translator function or
  already-translated labels, so they stay free of the host.
- **Manifest and settings:** `metadata.yaml` and `_conf_schema.json` use `{"zh-CN": …, "en": …}` maps.
- **Commands:** English names, Chinese aliases (table above).
- **Dates:** one parser for days and one for ranges, as in the original, extended with English:
  `today`, `tomorrow`, `yesterday`, `day after tomorrow`, `Sep 17`, `17 September 2026`, `9/17`,
  `2026-09-17`, weekday names (`wed`, `Wednesday`, `this friday`, `next monday`, `last monday`,
  and Chinese `周三`, `星期三`, `下周一`, `上周一`, `本周五`), and ranges with `..`, `~`, `to`,
  `through`, `至`, `到`. A bare weekday means the next one on or after today; `this` / `本周` the one
  in the current Monday–Sunday week. Range words: `this week`, `next week`, `last week`,
  `this month`, `next month`, `last month` (plus the Chinese ones the original had).
- **Input words stay bilingual:** status, field and action aliases (`正在上课` / `current`) are
  parsed in both languages whatever the chat language, because users and the model copy them.
- **Limits of the host:** command `/help` lines come from docstrings and tool descriptions from
  the decorator, and ShiritaiBot translates neither from plugin catalogs. Docstrings are bilingual
  ("Chinese / English") until the framework can resolve plugin catalog keys there (framework ask,
  nice to have).
- **Docs:** `README.md` (Chinese) and `README.en.md` (English), linked to each other.
- **Small fix on the way:** the original read `10月1日 至 10月8日` (with spaces) as the two named
  days, so `/休假` marked 2 days instead of 8. A spaced range word now makes a range for
  `/day_off` and `/clear_day`; `/swap_day` still reads it as glue between its two dates.

## 7. Tests

- **Ported unit tests:** the original's 13 test files, with the AstrBot stub loader replaced by a
  stub of `shiritaibot.api`, the store pointed at a temp folder, and expectations rewritten where
  text moved to the catalogs.
- **New unit tests:** English date parsing (days, weekdays, ranges, nicknames left alone); both
  catalogs have the same keys and placeholders; every command and tool reply rendered in `en`
  contains no CJK except user data, and no raw `namespace.key`; permissions for tools and commands
  (member, group admin, owner, private chat); `@` resolution from segments and from the mention
  cache; downloads (host allow-list, size caps, `get_file` fallback); zip limits (size, entry
  count, unpacked size, path names never used); store calls run off the event loop; renders in
  both languages.
- **Real host:** a ShiritaiBot `main` worktree in the scratchpad, `--home` in a throwaway folder,
  the plugin copied to `<home>/plugins/srtb_plugin_course_schedule/`. Check that it loads (manifest,
  settings, dependency resolution, tools with risk), then drive commands and tools through the
  host's own dispatch in both languages, and a WebUI chat command end to end.

## 8. Results of the real-host test

Against ShiritaiBot `main` (`caf09bf`, 0.7.1) with a throwaway home:

- `shiritaibot sync` resolved the plugin's dependencies with Core's lock (after the dateutil fix).
- The plugin loaded without errors: 11 commands, 1 listener, `course_find` (safe) and
  `course_edit` (normal) as declared; reload and `terminate()` ran cleanly.
- Commands and the auto-import listener ran through `HookBus.dispatch` in zh-CN and en; replies
  followed the locale, also inside the background tasks commands run in. The English run had no
  Chinese except the user's own input.
- Both tools ran through `ToolRegistry.execute` (schema validation and permissions) in both
  languages. A group context without a configured adapter is denied by the host (`adapter_invalid`),
  as expected in a home with no QQ connection.
- `shiritaibot run` with WebUI chat: a pasted `.ics` was imported, `/课表 明天` answered in Chinese,
  and after `/lang en`, `/classes tomorrow` and `/class_rank this month` answered in English.

Repeated on 2026-12-17 against a freshly fetched `main` (`b019112`), with the review fixes:
the same results, and no tracebacks in the server log.

Not tested against a live QQ account: file downloads, `@` segments, group roles and
`get_group_member_list` were exercised with a fake OneBot client only.

## 9. Review

My own pass and a fresh subagent's review of `21d2194..HEAD`. Fixed, each with a test that fails
on the previous code:

1. The auto-import listener downloaded inline. OneBot handles events one at a time, so a slow
   download held up every later message for up to 30 s. It now stops the event and imports in a
   task of its own (cancelled by `terminate()`), and refuses someone else's
   `schedule<QQ>.ics` before downloading.
2. `FREQ=SECONDLY` / `MINUTELY` rules (accepted by the original too) made one member's course
   expand to millions of occurrences: 460 MB for a one-week ranking. Rules finer than daily are
   refused on edit, import and backup restore; expansion stops at 1,000 occurrences per event
   and window; `course_find` ranges are capped at 366 days.
3. An unreadable RRULE in an imported file was stored as escaped text and later broke that
   member's edits and every export. It is refused on import, and saving or exporting such stored
   data now replies with an error or exports the stored calendar instead of failing.
4. Range ends without a year picked their nearest year on their own (`9/1..1/15` in July came
   out reversed). An end without a year now follows its start.
5. Tools fell back to the only remembered `@` mention even when its name did not match, which
   could edit the wrong member. Tools now need the name to match.
6. A replied-to message fetched with `get_msg` was not checked to come from the same chat.
7. English plural in the export fallback text.
8. Single-member exports shared one file name per member across chats; they are stored under a
   unique name now (the name the user sees is unchanged).

Also fixed in my own pass: `/export_schedule ics` alone refused ordinary members, the avatar cache
could raise when two renders evicted at once (also in the original), and a backup member that
could not be serialized failed the whole import (now that member is skipped with a reason).

Kept on purpose: `course_edit` is `chat=True`. PLUGINS.en.md describes `chat=True` for read-only
tools, but group chats run in chat mode, and without it group members could not edit their own
timetable through the AI as they could in the original. The plugin checks the sender's rights
itself, and the host's permission policy still decides by risk (`normal`).

## 10. Out of scope for now

The WebUI page, a configurable time zone, Feishu-specific file import, and migration of an AstrBot
SQLite file (an exported `.zip` works instead).
