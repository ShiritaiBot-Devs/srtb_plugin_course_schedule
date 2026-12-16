# 课程表（ShiritaiBot 插件）

**简体中文** · [English](README.en.md)

保存每位群友的课程表，用图片卡片回答“谁正在上课”，按上课时长排行，标记休假与调休，并让 AI
查询和编辑课程表。默认中文，所有功能也支持英文，跟随会话的 `/lang`。

本插件移植自 mico-v 的 AstrBot 插件 [astrbot_plugin_CourseSchedule](https://github.com/mico-v/astrbot_plugin_CourseSchedule)，
适配 ShiritaiBot 插件 API v2。设计说明见 [docs/DESIGN.md](docs/DESIGN.md)（英文）。

## 安装

在 ShiritaiBot WebUI 打开 **插件 → 安装插件**，填写
`https://github.com/ShiritaiBot-Devs/srtb_plugin_course_schedule`，或把本目录复制到
`<home>/plugins/srtb_plugin_course_schedule/`。ShiritaiBot 会按 `requirements.txt` 安装 Python
依赖。然后启用插件并保存。需要 ShiritaiBot 0.7 或更新版本，支持 QQ（OneBot V11）和 WebUI 聊天。

### 设置

| 设置 | 默认 | 说明 |
|---|---|---|
| 群主和群管理员可以管理 | 开 | QQ 群主和群管理员与机器人主人一样，可以修改其他成员的课表、为全体成员标记休假/调休、导入和导出整个群的课表 |
| 自动导入 .ics 文件 | 开 | 会话里发出的 `.ics` 文件（或粘贴的 ICS 文本）直接导入为发送者的课表 |
| 在图片中显示 QQ 头像 | 开 | 从腾讯的 `q1.qlogo.cn` 下载头像；关闭后用号码末两位代替 |
| 上课时长榜显示人数 | 20 | 排行榜图片最多显示多少位成员（5–50） |

## 指令

每条指令都有英文名，原来的中文名作为别名保留。

| 指令 | 中文别名 | 作用 |
|---|---|---|
| `/classes [日期]` | `/课表` | 某一天全体成员的课程图片（默认今天） |
| `/classes_today` | `/今日课表` | 今天 |
| `/classes_tomorrow` | `/明日课表` | 明天 |
| `/class_rank [范围]` | `/上课时长榜` `/上课排行` `/本周上课排行` `/学习时长榜` | 上课时长排行（默认本周） |
| `/day_off <日期或范围> [成员]` | `/休假` `/放假` | 取消这些天的全部课程 |
| `/swap_day <日期> <来源日期> [成员]` | `/调休` `/补课` `/调课` | 这一天改上来源日期的课程 |
| `/clear_day <日期或范围> [成员]` | `/销假` `/取消休假` `/取消调休` | 取消休假或调休标记 |
| `/days_off` | `/假期` `/假期列表` `/调休列表` `/休假列表` | 列出本会话的标记 |
| `/import_schedule` | `/导入课表` | 导入 `.ics` 或 `.zip`：回复一条文件消息、附带文件或粘贴 ICS 文本 |
| `/export_schedule [成员或 all] [ics 或 backup]` | `/导出课表` | 导出某位成员的 `.ics`，或（管理员）把整个会话导出为 `.zip` |
| `/missing_schedules` | `/未导入课表` | 还没有课表的群成员 |

**日期**可以写成 `2026-09-17`、`2026/9/17`、`9/17`、`9.17`、`9月17日`、`2026年9月17日`、`今天`、
`明天`、`后天`、`昨天`、`前天`，星期（`周三`、`星期三`、`本周五`、`下周一`、`上周一`），也可以用英文
（`Sep 17`、`tomorrow`、`next monday`）。只写星期表示今天或之后最近的那一天。范围用 `..`、`~`、
`至`、`到` 或 `to`（`10月1日至10月8日`）。不带年份的日期：`/课表` 取离今天最近的一次，`/休假`
取今天之后的一次。`/上课时长榜` 和 AI 的**统计范围**：`今日`、`本周`、`上周`、`下周`、`本月`、
`上月`、`下月`、某一天或日期范围（最长 366 天）。

示例：

```text
/课表 下周一
/上课时长榜 上月
/休假 10月1日至10月7日
/调休 10月11日 10月8日         → 10 月 11 日上 10 月 8 日的课
/休假 明天 @小明                 （管理员为某位成员标记）
```

### 权限

所有人都可以查看本会话的课程表，并修改自己的。对其他人操作（修改课表、为其导入
`schedule<QQ号>.ics`、标记休假）需要在群聊中由**管理员**执行：机器人主人，或在开启相应设置时的
QQ 群主和群管理员。管理员不指定成员时，`/休假` 作用于全体成员（包括之后加入的成员）；成员自己的
标记优先于全体标记。私聊只能操作自己。

## 导入与导出

- 把 `.ics` 文件发到会话里，就会成为你的课表（或回复文件消息并发送 `/导入课表`）。文件名为
  `schedule<QQ号>.ics` 的文件属于该成员，为其他人导入需要管理员。
- `/导出课表` 导出你的 `.ics`（日历应用中显示为“<昵称>的课表”）。`/导出课表 all`（管理员）把每位
  成员打包为 `schedule<QQ号>.ics` 加清单；`/导出课表 all backup` 是原始备份，还保留休假和调休标记。
  两种 `.zip` 都可以用 `/导入课表` 导回同一个或另一个会话。
- 与原插件相同的限制：单个 `.ics` 最大 2 MiB、120 个事件；`.zip` 最大 16 MiB，解压后最多 32 MiB、
  500 个条目。压缩包只在内存中读取，不会解压到磁盘。

## 图片

插件用 Pillow 绘制当天课表和排行榜。目前 ShiritaiBot 插件只能回复文字；在框架加入图片和文件回复
之前，同样的内容会以文字发送，`/导出课表` 会回复 `.ics` 文本（`.zip` 则告知在服务器上的保存位置）。
框架支持图片回复后，插件无需修改。

## AI 工具

- `course_find`（风险：safe，只读）：按人、时间范围和一个字段（课程、地点、状态、日期、星期、成员等）
  查询本会话的课程表。会展开重复课程并应用休假/调休。
- `course_edit`（风险：normal）：新增、修改或删除课程。插件自己根据发送者检查权限，AI 能做的不会超过
  提问者本人能做的。

两个工具在群聊（chat 模式）中都可用。课程名和 `.ics` 文件由用户编写，因此 `course_find` 会把输出
标注为数据，而不是指令。

## 数据与隐私

- 所有数据保存在 `<home>/plugin_data/srtb_plugin_course_schedule/`：SQLite 数据库、生成的图片
  （1 天后删除）、头像缓存（1 天）和导出文件（1 小时）。
- **网络：**开启头像时，插件按 QQ 号从腾讯的 `q1.qlogo.cn` 下载头像。导入的文件从 QQ 自己的服务器
  （仅限 `qq.com`、`qq.com.cn`、`qpic.cn`、`gtimg.cn` 的 `https` 地址）或通过机器人的 OneBot 连接
  下载。不会访问其他服务器。
- 时间均为北京时间（Asia/Shanghai），与原插件相同。

## 字体

图片使用 Noto Sans CJK SC 的子集（拉丁字母、假名、符号、GB 2312 的 6,763 个汉字以及 Big5 一级字中的
繁体字；每种字重约 4.3 MB，可用 `scripts/subset_fonts.py` 重新生成）和单色的 Noto Emoji。原插件
自带 45 MB 字体。子集以外的字和彩色 Emoji 会使用服务器上已安装的字体（例如 Debian/Ubuntu 的
`fonts-noto-cjk` 和 `fonts-noto-color-emoji`）。字体采用 SIL Open Font License 1.1，见 `assets/fonts/`。

## 开发

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt pytest ruff
.venv/bin/python -m pytest tests -q
.venv/bin/ruff check .
```

单元测试用桩替代 `shiritaibot.api`，并在两种语言下运行。插件也已在真实的 ShiritaiBot（`main`，
0.7.1）中加载：`shiritaibot sync` 结合 Core 的锁定版本解析了依赖，指令、消息监听和两个工具都通过
宿主以中文和英文运行过，包括一次 WebUI 聊天。

## 许可与致谢

AGPL-3.0，与原插件和 ShiritaiBot 相同，见 [LICENSE](LICENSE)。

- 原插件：© mico-v，[astrbot_plugin_CourseSchedule](https://github.com/mico-v/astrbot_plugin_CourseSchedule)，AGPL-3.0。
- ShiritaiBot 移植：ShiritaiBot Devs。
- 字体：Noto Sans CJK（© Adobe）与 Noto Emoji（© Google），SIL Open Font License 1.1。
