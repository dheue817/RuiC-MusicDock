"""第三方公开聚合镜像。

这里只做一件事：把「某个平台的歌曲 ID」换成一条公开可访问的音频直链。
不登录、不携带任何账号 Cookie，也不解密受保护音频。

网易云的无损直链在许多公开镜像上可以直接取到；镜像不可用时调用方会
自动回落到官方公开接口的 320K / 128K，不会让下载卡死。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from ..config import MIRRORS_ENABLED
from ..http import FetchError, dig, fetch, parse_json, probe_audio
from ..models import AudioTarget
from ..quality import normalize_ext

_GD_API = "https://music-api.gdstudio.xyz/api.php"
_GD_HEADERS = {
    "Referer": "https://music.gdstudio.xyz/",
    "Origin": "https://music.gdstudio.xyz",
    "Accept": "application/json, text/plain, */*",
}

# 直链有有效期，缓存几分钟即可，避免重复解析触发镜像限流。
_CACHE_TTL = 360
_cache: dict[str, tuple[float, AudioTarget]] = {}
_lock = asyncio.Semaphore(1)
_enabled = MIRRORS_ENABLED


def mirror_available() -> bool:
    return _enabled


def set_enabled(value: bool) -> None:
    global _enabled
    _enabled = bool(value)


def _cached(song_id: str) -> AudioTarget | None:
    item = _cache.get(song_id)
    if not item:
        return None
    created, target = item
    if time.time() - created > _CACHE_TTL:
        _cache.pop(song_id, None)
        return None
    return target


async def resolve_netease_lossless(
    client: httpx.AsyncClient, song_id: str
) -> AudioTarget | None:
    """从 GD 音乐台取网易云 FLAC。失败返回 None，由调用方回落。"""
    if not _enabled:
        return None
    hit = _cached(song_id)
    if hit:
        return hit

    # 镜像对并发很敏感，串行化并保留退避。
    async with _lock:
        hit = _cached(song_id)
        if hit:
            return hit
        for attempt in range(2):
            try:
                response = await fetch(
                    client,
                    "GET",
                    _GD_API,
                    params={
                        "types": "url",
                        "source": "netease",
                        "id": song_id,
                        "br": "999",
                    },
                    headers=_GD_HEADERS,
                    attempts=2,
                    timeout=15.0,
                )
                if response.status_code in {429, 503}:
                    await asyncio.sleep(2.0 * (attempt + 1))
                    continue
                if response.status_code >= 400:
                    continue
                payload: Any = parse_json(response.text)
                url = str(dig(payload, "url", default="") or "")
                if not url.startswith("http"):
                    continue
                bitrate = int(float(dig(payload, "br", default=0) or 0))
                size = int(float(dig(payload, "size", default=0) or 0))
                ext = "flac" if ("flac" in url.lower() or bitrate >= 900) else normalize_ext(url.rsplit(".", 1)[-1])
                target = AudioTarget(
                    url=url,
                    ext=ext,
                    bitrate=bitrate,
                    quality="flac" if ext == "flac" else "320k",
                    size=size,
                    provider="GD 音乐台 · 公开镜像",
                )
                if ext == "flac":
                    _cache[song_id] = (time.time(), target)
                    return target
            except (FetchError, ValueError, TypeError):
                if attempt == 0:
                    await asyncio.sleep(1.5)
                continue
    return None


async def verify_lossless(
    client: httpx.AsyncClient, target: AudioTarget
) -> bool:
    """下载前确认真的是音频，且体积不像被截断的试听片段。"""
    try:
        info = await probe_audio(client, target.url, headers=target.headers)
    except Exception:
        return False
    if not info.get("ok"):
        return False
    if target.size and info.get("size") and info["size"] < target.size * 0.8:
        return False
    return info.get("ext") in {"flac", "mp3", "m4a", "ogg", "wav", "aiff"}
