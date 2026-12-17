"""Load the plugin without a ShiritaiBot installation.

The modules in ``plugin/`` import only each other, so a test can expose the
repository as a package and import the module it needs; relative imports pull
in the rest.  ``main.py`` imports ``shiritaibot.api``, so a minimal stub of it
is registered first (the real host is exercised separately, see README).

``make_t(locale)`` mirrors the host's ``plugin_text``: the locale's catalog,
then zh-CN, then the key itself; ``key_one`` / ``key_other`` when a ``count``
parameter is given; ``{name}`` placeholders filled, unknown ones kept.

Every test file passes its own ``package_name`` so the modules it loads live in
their own namespace in ``sys.modules``.
"""

from __future__ import annotations

import enum
import importlib
import json
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ROOT / "locales"


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            result.update(_flatten(value, path))
        else:
            result[path] = str(value)
    return result


def catalog(locale: str) -> dict[str, str]:
    return _flatten(json.loads((LOCALES / f"{locale}.json").read_text(encoding="utf-8")))


class _Params(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def make_t(locale: str = "zh-CN") -> Callable[..., str]:
    entries = {name: catalog(name) for name in dict.fromkeys((locale, "zh-CN"))}

    def t(key: str, /, **params: Any) -> str:
        text = None
        for name, table in entries.items():
            if "count" in params:
                form = "one" if name == "en" and params["count"] == 1 else "other"
                text = table.get(f"{key}_{form}")
            text = text or table.get(key)
            if text is not None:
                break
        return key if text is None else text.format_map(_Params(params))

    t.locale = locale  # type: ignore[attr-defined]
    return t


# ---------------------------------------------------------------------------
# shiritaibot.api stub: the same names and shapes as ShiritaiBot 0.7's API.


@dataclass
class MessageResult:
    text: str


@dataclass(eq=False)
class MessageEvent:
    session: str
    text: str
    sender_id: str
    sender_name: str = ""
    platform: str = "qq"
    adapter: str = ""
    group_id: str = ""
    message_id: str = ""
    is_owner: bool = False
    is_wake: bool = True
    segments: list = field(default_factory=list)
    raw: dict = field(default_factory=dict)
    user_id: str = ""
    user_tier: str = ""
    channel_ref: str = ""
    sent: list = field(default_factory=list)
    _stopped: bool = False

    @property
    def is_group(self) -> bool:
        return bool(self.group_id)

    def get_sender_name(self) -> str:
        return self.sender_name or self.sender_id

    def plain_result(self, text: str) -> MessageResult:
        return MessageResult(str(text))

    async def send(self, result: Any) -> None:
        self.sent.append(result.text if isinstance(result, MessageResult) else str(result))

    def stop_event(self) -> None:
        self._stopped = True

    @property
    def is_stopped(self) -> bool:
        return self._stopped


@dataclass
class ToolContext:
    session: str
    actor: str
    mode: str = "chat"
    owner: bool = False
    group: bool = False
    actor_name: str = ""
    channel_ref: str = ""

    @property
    def channel(self) -> str:
        return self.channel_ref or self.session


class PublicError(Exception):
    """An error whose message is meant for the user (already translated)."""


class PluginSettings(dict):
    async def save_config(self) -> None:
        pass


class _Logger:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def log(self, *args: Any) -> None:
        self.lines.append(" ".join(map(str, args)))

    warning = error = debug = log


class Context:
    def __init__(self, data_dir: Path, locale: str = "zh-CN", platforms: dict | None = None):
        self.id = "srtb_plugin_course_schedule"
        self.data_dir = data_dir
        self.logger = _Logger()
        self.locale = locale
        self.platforms = platforms or {}

    def t(self, key: str, /, **params: Any) -> str:
        return make_t(self.locale)(key, **params)

    def get_platform(self, adapter_id: str) -> Any:
        return self.platforms.get(adapter_id)


class Plugin:
    def __init__(self, context: Context, config: PluginSettings | None = None):
        self.context = context
        self.config = config

    @property
    def name(self) -> str:
        return self.context.id

    @property
    def data_dir(self) -> Path:
        return self.context.data_dir

    @property
    def logger(self) -> _Logger:
        return self.context.logger

    def t(self, key: str, /, **params: Any) -> str:
        return self.context.t(key, **params)


class MessageType(enum.Flag):
    PRIVATE = enum.auto()
    GROUP = enum.auto()
    ALL = PRIVATE | GROUP


class _Hook:
    """Records registrations the way the host reads them."""

    def __init__(self) -> None:
        self.registry: list[tuple[str, str, dict]] = []

    def _record(self, kind: str, **options: Any) -> Callable:
        def decorate(func: Callable) -> Callable:
            self.registry.append((kind, func.__name__, options))
            return func

        return decorate

    def command(self, name: str, aliases=(), priority: int = 0) -> Callable:
        return self._record("command", name=name, aliases=set(aliases))

    def message_type(self, types=MessageType.ALL, priority: int = 0) -> Callable:
        return self._record("message", types=types)

    def llm_tool(self, name: str | None = None, *, risk: str, **options: Any) -> Callable:
        assert risk in {"safe", "normal", "sensitive", "dangerous"}
        return self._record("llm_tool", name=name, risk=risk, **options)


def install_api_stub() -> types.ModuleType:
    if "shiritaibot.api" in sys.modules:
        return sys.modules["shiritaibot.api"]
    root = types.ModuleType("shiritaibot")
    api = types.ModuleType("shiritaibot.api")
    for value in (MessageEvent, MessageResult, ToolContext, PluginSettings, Context, Plugin, MessageType, PublicError):
        setattr(api, value.__name__, value)
    api.hook = _Hook()
    root.api = api
    sys.modules["shiritaibot"] = root
    sys.modules["shiritaibot.api"] = api
    return api


def load_plugin_module(package_name: str, module_name: str) -> types.ModuleType:
    """Import ``plugin/<module_name>.py`` (or ``main`` for the entry point)."""
    install_api_stub()
    if package_name not in sys.modules:
        package = types.ModuleType(package_name)
        package.__path__ = [str(ROOT)]
        sys.modules[package_name] = package
    if module_name == "main":
        return importlib.import_module(f"{package_name}.main")
    return importlib.import_module(f"{package_name}.plugin.{module_name}")


# ---------------------------------------------------------------------------
# Render helpers: a context in a throwaway folder and defaults for the labels.

_RENDER_ROOT = Path(__import__("tempfile").mkdtemp(prefix="course_schedule_render_"))


def render_context(render: types.ModuleType, *, fetch_avatars: bool = True, root: Path | None = None):
    base = root or _RENDER_ROOT
    return render.RenderContext(
        images_dir=base / "images",
        avatars_dir=base / "avatars",
        fetch_avatars=fetch_avatars,
        unknown_member="?",
        empty_text="暂无成员课程数据",
        elapsed="{ms} ms",
    )


def draw_rows(render: types.ModuleType, title: str, rows: list, filename: str, **kwargs: Any) -> str:
    context = kwargs.pop("context", None) or render_context(render)
    kwargs.setdefault("subtitle", "副标题")
    kwargs.setdefault("legend", [])
    kwargs.setdefault("footer", "实时状态")
    return render._draw_rows_image(title, rows, filename, context, **kwargs)
