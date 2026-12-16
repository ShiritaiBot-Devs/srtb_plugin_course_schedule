# Course schedule (ShiritaiBot plugin)

[简体中文](README.md) · **English**

Saves each group member's class timetable, answers "who has class now" with picture cards, ranks
members by hours in class, marks days off and make-up days, and lets the AI look up and edit
timetables. Chinese is the default; everything also works in English and follows the chat's
`/lang`.

This is a port of [mico-v/astrbot_plugin_CourseSchedule](https://github.com/mico-v/astrbot_plugin_CourseSchedule)
(an AstrBot plugin by mico-v) to the ShiritaiBot plugin API v2. The design notes are in
[docs/DESIGN.md](docs/DESIGN.md).

## Install

In the ShiritaiBot WebUI, open **Plugins → Install plugin** and enter
`https://github.com/ShiritaiBot-Devs/srtb_plugin_course_schedule`, or copy this folder to
`<home>/plugins/srtb_plugin_course_schedule/`. ShiritaiBot installs the Python dependencies from
`requirements.txt`. Then enable the plugin and save. It needs ShiritaiBot 0.7 or newer and works
on QQ (OneBot V11) and in WebUI chat.

### Settings

| Setting | Default | Meaning |
|---|---|---|
| Group owners and admins can manage | on | QQ group owners and admins may, like the bot owner, change other members' timetables, mark days off for everyone, and import or export the whole group |
| Import .ics files automatically | on | A `.ics` file sent in the chat (or ICS text pasted into it) becomes the sender's timetable |
| Show QQ avatars in pictures | on | Downloads avatars from Tencent's `q1.qlogo.cn`; off draws the last two digits instead |
| Members on the ranking | 20 | How many members the ranking picture shows (5–50) |

## Commands

Each command has an English name and the original Chinese names as aliases.

| Command | Chinese aliases | What it does |
|---|---|---|
| `/classes [date]` | `/课表` | Picture of everyone's classes on a day (default today) |
| `/classes_today` | `/今日课表` | Today |
| `/classes_tomorrow` | `/明日课表` | Tomorrow |
| `/class_rank [range]` | `/上课时长榜` `/上课排行` `/本周上课排行` `/学习时长榜` | Ranking by hours in class (default this week) |
| `/day_off <date or range> [member]` | `/休假` `/放假` | Cancel every class on those days |
| `/swap_day <date> <source date> [member]` | `/调休` `/补课` `/调课` | That day runs the source day's classes |
| `/clear_day <date or range> [member]` | `/销假` `/取消休假` `/取消调休` | Remove a day off or make-up day |
| `/days_off` | `/假期` `/假期列表` `/调休列表` `/休假列表` | List the markers in this chat |
| `/import_schedule` | `/导入课表` | Import a `.ics` or `.zip`: reply to a file message, attach it, or paste ICS text |
| `/export_schedule [member or all] [ics or backup]` | `/导出课表` | Export one member's `.ics`, or (managers) the whole chat as a `.zip` |
| `/missing_schedules` | `/未导入课表` | Group members who have no timetable yet |

**Dates** can be written `2026-09-17`, `2026/9/17`, `9/17`, `9.17`, `Sep 17`, `17 September 2026`,
`today`, `tomorrow`, `yesterday`, `the day after tomorrow`, weekday names (`wed`, `Wednesday`,
`this friday`, `next monday`, `last monday`), or in Chinese (`9月17日`, `明天`, `周三`, `下周一`).
A bare weekday is the next one on or after today. Ranges use `..`, `~`, `to` or `through`
(`Oct 1 to Oct 8`). A date without a year means the closest one for `/classes` and the next one for
`/day_off`. **Ranges** for `/class_rank` and the AI: `today`, `this week`, `last week`,
`next week`, `this month`, `last month`, `next month`, one date or a date range (at most 366 days).

Examples:

```text
/classes next monday
/class_rank last month
/day_off Oct 1 to Oct 7
/swap_day Oct 11 Oct 8          → Oct 11 runs Oct 8's classes
/day_off tomorrow @Alice         (a manager marking one member)
```

### Who may do what

Everyone can view the chat's timetables and change their own. Acting on someone else
(editing their timetable, importing a `schedule<QQ number>.ics` for them, marking their days)
needs a group chat and a **manager**: the bot owner, or a QQ group owner or admin when that
setting is on. A manager's `/day_off` without a member applies to everyone, including members
who join later; a member's own marker wins over the everyone marker. In private chats you can only
act on yourself.

## Importing and exporting

- Send a `.ics` file to the chat and it becomes your timetable (or reply to a file message with
  `/import_schedule`). A file named `schedule<QQ number>.ics` belongs to that member, so importing
  it for someone else is a manager action.
- `/export_schedule` gives your `.ics` (calendar apps show it as "<name>'s classes").
  `/export_schedule all` (managers) packs every member as `schedule<QQ number>.ics` plus a
  manifest; `/export_schedule all backup` is a raw backup that also keeps days off and make-up
  days. Either `.zip` can be imported back with `/import_schedule`, into the same chat or another.
- Limits, as in the original: a `.ics` at most 2 MiB and 120 events; a `.zip` at most 16 MiB,
  32 MiB unpacked and 500 entries. Archives are read in memory and never unpacked to disk.

## Pictures

The plugin draws the day view and the ranking with Pillow. ShiritaiBot plugins can only reply with
text for now; until the framework adds image and file replies, the same content is sent as text,
and `/export_schedule` replies with the `.ics` text (or, for a `.zip`, where it was saved on the
server). Nothing in the plugin needs to change when image replies arrive.

## The AI tools

- `course_find` (risk: safe, read-only): looks up timetables in the current chat by person, time
  range and one field (course, location, status, date, weekday, member…). Recurring classes are
  expanded and days off are applied.
- `course_edit` (risk: normal): creates, updates or deletes a course. The plugin checks the sender's
  rights itself, so the AI can never do more than the person asking could.

Both work in group chats (chat mode). Course names and `.ics` files are written by users, so
`course_find` marks its output as data, not instructions.

## Data and privacy

- Everything is stored in `<home>/plugin_data/srtb_plugin_course_schedule/`: an SQLite database,
  generated pictures (deleted after a day), the avatar cache (a day) and exports (an hour).
- **Network:** with avatars on, the plugin downloads QQ avatars by QQ number from Tencent's
  `q1.qlogo.cn`. Imported files are downloaded from QQ's own servers (only `https` on `qq.com`,
  `qq.com.cn`, `qpic.cn` and `gtimg.cn`) or through the bot's OneBot connection. Nothing else is
  contacted.
- Times use China Standard Time (Asia/Shanghai), as in the original.

## Fonts

The pictures use subsets of Noto Sans CJK SC (Latin, kana, symbols, the 6,763 hanzi of GB 2312 and
the traditional hanzi of Big5 level 1; about 4.3 MB per weight, rebuilt with
`scripts/subset_fonts.py`) and the monochrome Noto Emoji. The original shipped 45 MB of fonts.
Characters outside the subset and colour emoji are drawn with fonts installed on the server when
there are any (for example `fonts-noto-cjk` and `fonts-noto-color-emoji` on Debian/Ubuntu). The
fonts are under the SIL Open Font License 1.1; see `assets/fonts/`.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt pytest ruff
.venv/bin/python -m pytest tests -q
.venv/bin/ruff check .
```

The unit tests stub `shiritaibot.api` and run both languages. The plugin has also been loaded in a
real ShiritaiBot (`main`, 0.7.1): `shiritaibot sync` resolved its dependencies with Core's lock,
and commands, the listener and both tools ran through the host in Chinese and English, including
a WebUI chat session.

## License and credits

AGPL-3.0, like the original and ShiritaiBot; see [LICENSE](LICENSE).

- Original plugin: © mico-v, [astrbot_plugin_CourseSchedule](https://github.com/mico-v/astrbot_plugin_CourseSchedule), AGPL-3.0.
- ShiritaiBot port: ShiritaiBot Devs.
- Fonts: Noto Sans CJK (© Adobe) and Noto Emoji (© Google), SIL Open Font License 1.1.
