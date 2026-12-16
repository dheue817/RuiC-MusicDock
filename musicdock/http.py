"""HTTP 基础设施：统一 UA、重试、宽容 JSON 解析、音频探测。"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import re
from typing import Any

import httpx

from .config import HTTP_TIMEOUT
from .quality import ext_from_mime

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": UA,
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


class FetchError(RuntimeError):
    pass


def _normalize_no_proxy() -> None:
    """httpx 0.29 会把 NO_PROXY 里的 "[::1]" 当成非法端口而启动失败。"""
    for key in ("NO_PROXY", "no_proxy"):
        value = os.environ.get(key)
        if not value or "[" not in value:
            continue
        parts = [part.strip().replace("[", "").replace("]", "") for part in value.split(",")]
        os.environ[key] = ",".join(part for part in parts if part)


_normalize_no_proxy()


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(HTTP_TIMEOUT, connect=8.0),
        follow_redirects=True,
        headers=DEFAULT_HEADERS,
        limits=httpx.Limits(max_connections=24, max_keepalive_connections=12),
    )


async def fetch(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    attempts: int = 3,
    retry_status: tuple[int, ...] = (429, 500, 502, 503, 504),
    **kwargs: Any,
) -> httpx.Response:
    """带退避的请求。4xx 不重试，避免把鉴权失败放大成请求风暴。"""
    kwargs.setdefault("follow_redirects", True)
    headers = dict(DEFAULT_HEADERS)
    headers.update(kwargs.pop("headers", {}) or {})
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = await client.request(method, url, headers=headers, **kwargs)
            if response.status_code in retry_status and attempt < attempts - 1:
                await asyncio.sleep(0.8 * (2**attempt))
                continue
            return response
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
            if attempt < attempts - 1:
                await asyncio.sleep(0.8 * (2**attempt))
    raise FetchError(f"请求失败：{url}（{last_error or '多次重试仍失败'}）")


def parse_json(text: str) -> Any:
    """解析 JSON / JSONP / 单引号伪 JSON / 前后夹带杂质的 JSON。"""
    raw = (text or "").strip()
    if not raw:
        raise FetchError("响应为空")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    match = re.search(r"^[^(]*\((.+)\)\s*;?\s*$", raw, re.S)
    if match:
        raw = match.group(1).strip()
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass

    start_candidates = [idx for idx in (raw.find("{"), raw.find("[")) if idx >= 0]
    if start_candidates:
        start = min(start_candidates)
        end = max(raw.rfind("}"), raw.rfind("]"))
        if end > start:
            snippet = raw[start : end + 1]
            try:
                return json.loads(snippet)
            except json.JSONDecodeError:
                pass
            try:
                return ast.literal_eval(snippet)
            except (ValueError, SyntaxError):
                pass
    try:
        return ast.literal_eval(raw)
    except (ValueError, SyntaxError) as exc:
        raise FetchError(f"无法解析响应：{raw[:120]}") from exc


async def fetch_json(client: httpx.AsyncClient, method: str, url: str, **kwargs: Any) -> Any:
    response = await fetch(client, method, url, **kwargs)
    if response.status_code >= 400:
        raise FetchError(f"HTTP {response.status_code}: {url}")
    return parse_json(response.text)


def dig(data: Any, *path: Any, default: Any = None) -> Any:
    """安全地按路径取值，路径里可以用 int 取列表下标。"""
    current = data
    for key in path:
        if isinstance(current, dict):
            current = current.get(key)
        elif isinstance(current, list) and isinstance(key, int) and -len(current) <= key < len(current):
            current = current[key]
        else:
            return default
        if current is None:
            return default
    return current


def first_text(item: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = item.get(key)
        if value:
            return str(value)
    return ""


def parse_duration(value: Any) -> int:
    """支持 251、'251'、'04:11'、'1:02:03'、毫秒。"""
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 100_000:  # 毫秒
            number /= 1000
        return int(number)
    text = str(value).strip()
    if not text:
        return 0
    if ":" in text:
        parts = [int(p) for p in re.findall(r"\d+", text)]
        total = 0
        for part in parts:
            total = total * 60 + part
        return total
    digits = re.sub(r"[^\d.]", "", text)
    if not digits:
        return 0
    number = float(digits)
    if number > 100_000:
        number /= 1000
    return int(number)


def absolute_url(base: str, url: str) -> str:
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://") or url.startswith("https://"):
        return url
    if base.endswith("/") and url.startswith("/"):
        return base + url[1:]
    if not base.endswith("/") and not url.startswith("/"):
        return base + "/" + url
    return base + url


_MAGIC = (
    (b"fLaC", "flac"),
    (b"ID3", "mp3"),
    (b"OggS", "ogg"),
    (b"RIFF", "wav"),
    (b"FORM", "aiff"),
    (b"ftyp", "m4a"),
)


def sniff_ext(head: bytes) -> str:
    if len(head) >= 4:
        if head[4:8] == b"ftyp":
            return "m4a"
        for magic, ext in _MAGIC:
            if head.startswith(magic):
                return ext
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return "mp3"
    return ""


async def probe_audio(
    client: httpx.AsyncClient, url: str, headers: dict[str, str] | None = None, timeout: float = 12.0
) -> dict[str, Any]:
    """只取前 2KB 验证是不是真的音频，返回大小/格式/类型。"""
    lookups = {"Referer": "https://music.163.com/"}
    lookups.update(headers or {})
    request = client.build_request(
        "GET",
        url,
        headers={**DEFAULT_HEADERS, **lookups, "Range": "bytes=0-2047"},
        timeout=timeout,
    )
    response = await client.send(request, stream=True, follow_redirects=True)
    try:
        head = b""
        async for chunk in response.aiter_bytes():
            head += chunk
            if len(head) >= 2048:
                break
        content_type = response.headers.get("Content-Type", "")
        content_range = response.headers.get("Content-Range", "")
        total = 0
        match = re.search(r"/(\d+)$", content_range)
        if match:
            total = int(match.group(1))
        elif response.headers.get("Content-Length"):
            total = int(response.headers["Content-Length"])
        ext = sniff_ext(head) or ext_from_mime(content_type)
        return {
            "ok": response.status_code < 400
            and not content_type.lower().startswith("text/html")
            and bool(head),
            "status": response.status_code,
            "content_type": content_type,
            "size": total,
            "ext": ext,
            "head": head[:16],
        }
    finally:
        await response.aclose()
