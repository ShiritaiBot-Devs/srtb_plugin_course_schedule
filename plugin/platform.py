"""OneBot calls the plugin makes through ``context.get_platform(adapter).call``.

Group member lists, member roles, replied-to messages and file downloads.  The
adapter ID comes from the scope (``group:<adapter>:<group>``), so a call always
goes to the account the chat belongs to.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import time
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from .errors import UserError

# QQ's own HTTPS CDNs, the same allow-list the framework uses for QQ files.
QQ_FILE_HOSTS = ("qq.com", "qq.com.cn", "qpic.cn", "gtimg.cn")
ROLE_CACHE_SECONDS = 5 * 60
MEMBER_LIST_CACHE_SECONDS = 5 * 60
DOWNLOAD_TIMEOUT_SECONDS = 25


def parse_scope(scope: str) -> tuple[str, str, str]:
    """``group:qq-main:123`` -> ``("group", "qq-main", "123")``; unknown -> empty parts."""
    kind, _, rest = str(scope or "").partition(":")
    adapter, _, target = rest.rpartition(":")
    if kind not in {"group", "private"} or not adapter or not target:
        return kind, "", ""
    return kind, adapter, target


def qq_download_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or ""))
        host = parsed.hostname or ""
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and not parsed.username
        and not parsed.password
        and any(host == domain or host.endswith("." + domain) for domain in QQ_FILE_HOSTS)
    )


class QQPlatform:
    """Thin, failure-tolerant wrapper over the host's OneBot instances."""

    def __init__(self, get_platform: Callable[[str], Any]) -> None:
        self._get_platform = get_platform
        self._roles: dict[tuple[str, str, str], tuple[float, str]] = {}
        self._members: dict[tuple[str, str], tuple[float, list[dict[str, str]]]] = {}
        self._client: httpx.AsyncClient | None = None

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()
        self._roles.clear()
        self._members.clear()

    def _client_instance(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=20, follow_redirects=False)
        return self._client

    def platform(self, adapter: str) -> Any:
        if not adapter:
            return None
        try:
            return self._get_platform(adapter)
        except Exception:
            return None

    async def call(self, adapter: str, action: str, params: dict) -> Any:
        platform = self.platform(adapter)
        call = getattr(platform, "call", None)
        if not callable(call):
            raise UserError("platform.unavailable")
        return await call(action, params)

    # Group members --------------------------------------------------------------

    @staticmethod
    def normalize_members(result: Any) -> list[dict[str, str]]:
        rows = result if isinstance(result, list) else None
        if rows is None and isinstance(result, dict):
            inner = result.get("data")
            rows = inner if isinstance(inner, list) else None
        members: list[dict[str, str]] = []
        seen: set[str] = set()
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            user_id = str(row.get("user_id") or "").strip()
            if not user_id.isdigit() or user_id in seen:
                continue
            seen.add(user_id)
            name = str(row.get("card") or row.get("nickname") or "").strip()
            members.append({"user_id": user_id, "name": name or user_id, "role": str(row.get("role") or "")})
        return members

    async def group_members(self, adapter: str, group_id: str) -> list[dict[str, str]]:
        key = (adapter, group_id)
        cached = self._members.get(key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        try:
            result = await self.call(adapter, "get_group_member_list", {"group_id": int(group_id)})
        except UserError:
            raise
        except Exception as exc:
            raise UserError("platform.memberListFailed") from exc
        members = self.normalize_members(result)
        if not members:
            raise UserError("platform.memberListEmpty")
        self._members[key] = (time.monotonic() + MEMBER_LIST_CACHE_SECONDS, members)
        return members

    async def member_role(self, adapter: str, group_id: str, user_id: str) -> str:
        """``owner`` / ``admin`` / ``member``, or empty when it cannot be read."""
        if not (adapter and group_id.isdigit() and user_id.isdigit()):
            return ""
        key = (adapter, group_id, user_id)
        cached = self._roles.get(key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        try:
            result = await self.call(
                adapter, "get_group_member_info", {"group_id": int(group_id), "user_id": int(user_id)}
            )
        except Exception:
            return ""
        role = str(result.get("role") or "") if isinstance(result, dict) else ""
        if len(self._roles) > 2048:
            self._roles.clear()
        self._roles[key] = (time.monotonic() + ROLE_CACHE_SECONDS, role)
        return role

    async def message_segments(
        self, adapter: str, message_id: Any, *, group_id: str = "", user_id: str = ""
    ) -> list[dict]:
        """Segments of a replied-to message (``get_msg``), only if it is from this chat.

        A reply segment can carry any message ID, so the result must belong to
        the same group, or for a private chat be that user's or the bot's own
        message; otherwise nothing is returned.
        """
        try:
            result = await self.call(adapter, "get_msg", {"message_id": int(str(message_id).split(":")[-1])})
        except Exception:
            return []
        if not isinstance(result, dict):
            return []
        if group_id:
            if str(result.get("group_id") or "") != str(group_id):
                return []
        else:
            sender = result.get("sender") if isinstance(result.get("sender"), dict) else {}
            author = str(result.get("user_id") or sender.get("user_id") or "")
            bot = str(getattr(self.platform(adapter), "self_id", "") or "")
            if result.get("group_id") or author not in {str(user_id), bot}:
                return []
        message = result.get("message")
        return [item for item in message if isinstance(item, dict)] if isinstance(message, list) else []

    # Files ----------------------------------------------------------------------

    async def _fetch(self, url: str, max_bytes: int) -> bytes:
        chunks: list[bytes] = []
        size = 0
        async with self._client_instance().stream("GET", url) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes(65536):
                size += len(chunk)
                if size > max_bytes:
                    raise UserError("import.fileTooLarge", limit=max_bytes // 1024 // 1024)
                chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _decode(encoded: str, max_bytes: int) -> bytes:
        encoded = encoded.removeprefix("base64://")
        if len(encoded) > 4 * ((max_bytes + 2) // 3):
            raise UserError("import.fileTooLarge", limit=max_bytes // 1024 // 1024)
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise UserError("import.downloadFailed") from exc
        if len(data) > max_bytes:
            raise UserError("import.fileTooLarge", limit=max_bytes // 1024 // 1024)
        return data

    async def download(self, adapter: str, group_id: str, data: dict, max_bytes: int) -> bytes:
        """Bytes of one OneBot ``file`` segment, at most ``max_bytes``.

        Same order as the framework's own QQ file download: an allow-listed CDN
        URL, then ``get_group_file_url`` / ``get_private_file_url``, then
        ``get_file``.  Never follows redirects or other hosts.
        """
        try:
            declared = int(data.get("file_size") or data.get("size") or 0)
        except (TypeError, ValueError):
            declared = 0
        if declared > max_bytes:
            raise UserError("import.fileTooLarge", limit=max_bytes // 1024 // 1024)
        try:
            async with asyncio.timeout(DOWNLOAD_TIMEOUT_SECONDS):
                return await self._download(adapter, group_id, data, max_bytes)
        except UserError:
            raise
        except TimeoutError as exc:
            raise UserError("import.downloadTimeout") from exc
        except Exception as exc:
            raise UserError("import.downloadFailed") from exc

    async def _download(self, adapter: str, group_id: str, data: dict, max_bytes: int) -> bytes:
        url = str(data.get("url") or "")
        if qq_download_url(url):
            return await self._fetch(url, max_bytes)
        file_id = str(data.get("file_id") or data.get("id") or "")
        if not file_id:
            raise UserError("import.downloadFailed")
        action = "get_group_file_url" if group_id else "get_private_file_url"
        params: dict[str, Any] = {"file_id": file_id}
        if group_id:
            params.update(group_id=int(group_id), busid=data.get("busid", 0))
        try:
            result = await self.call(adapter, action, params)
            link = result.get("url") if isinstance(result, dict) else None
            if isinstance(link, str) and qq_download_url(link):
                return await self._fetch(link, max_bytes)
        except UserError:
            raise
        except Exception:
            pass
        result = await self.call(adapter, "get_file", {"file_id": file_id})
        if not isinstance(result, dict):
            raise UserError("import.downloadFailed")
        link = result.get("url")
        if isinstance(link, str) and qq_download_url(link):
            return await self._fetch(link, max_bytes)
        encoded = result.get("base64")
        if isinstance(encoded, str) and encoded:
            return await asyncio.to_thread(self._decode, encoded, max_bytes)
        raise UserError("import.downloadFailed")
