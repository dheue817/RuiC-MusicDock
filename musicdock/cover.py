"""专辑封面：取图、补齐、落盘。

下载一首歌时封面有三个来源，按顺序尝试：

1. 音源自己给的 `cover_url`（网易云、酷我、Jamendo、互联网档案馆等）；
2. 音源没有封面时（FMA、ccMixter 等），按「歌手 + 歌名」去 iTunes 搜一张；
3. 都拿不到就跳过，不影响音频下载。

拿到有效图片后，除了写进标签，还会在音频旁边单独存一份同名封面图。
"""

from __future__ import annotations

from pathlib import Path

import httpx

from .config import MAX_COVER_BYTES
from .http import FetchError, dig, fetch_json
from .models import Track

_ITUNES_SEARCH = "https://itunes.apple.com/search"
_MIME = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}


def cover_extension(data: bytes) -> str:
    """按文件头认图片格式，认不出返回空串。"""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def cover_mime(ext: str) -> str:
    return _MIME.get((ext or "").lstrip(".").lower(), "image/jpeg")


async def fetch_image(
    client: httpx.AsyncClient, url: str, timeout: float = 10.0
) -> bytes:
    """下载一张图片，超过体积上限或不是图片就放弃。"""
    if not url or not url.startswith("http"):
        return b""
    try:
        async with client.stream(
            "GET", url, timeout=httpx.Timeout(timeout, connect=6.0)
        ) as response:
            if response.status_code >= 400:
                return b""
            data = b""
            async for chunk in response.aiter_bytes(32 * 1024):
                data += chunk
                if len(data) > MAX_COVER_BYTES:
                    return b""
    except httpx.HTTPError:
        return b""
    return data if cover_extension(data) else b""


async def lookup_itunes_cover(
    client: httpx.AsyncClient, artists: list[str], title: str
) -> bytes:
    """按歌手 + 歌名去 iTunes 找封面，取 600x600 那张。"""
    query = " ".join([*(artists or []), title or ""]).strip()
    if not query:
        return b""
    try:
        payload = await fetch_json(
            client,
            "GET",
            _ITUNES_SEARCH,
            params={"term": query, "media": "music", "entity": "song", "limit": "1"},
            timeout=8.0,
        )
    except FetchError:
        return b""
    artwork = str(dig(payload, "results", 0, "artworkUrl100", default="") or "")
    if not artwork.startswith("http"):
        return b""
    large = artwork.replace("100x100bb", "600x600bb").replace("100x100", "600x600")
    return await fetch_image(client, large)


async def resolve_cover(
    client: httpx.AsyncClient, track: Track
) -> tuple[bytes, str]:
    """返回 (图片字节, 扩展名)；没有可用封面时返回 (b"", "")。"""
    data = await fetch_image(client, track.cover_url)
    if not data:
        data = await lookup_itunes_cover(client, track.artists, track.title)
    ext = cover_extension(data)
    return (data, ext) if data and ext else (b"", "")


def save_cover(audio_path: Path, data: bytes) -> Path | None:
    """把封面存成与音频同名的图片文件。"""
    ext = cover_extension(data)
    if not ext:
        return None
    target = audio_path.with_suffix(f".{ext}")
    try:
        target.write_bytes(data)
        return target
    except OSError:
        return None
