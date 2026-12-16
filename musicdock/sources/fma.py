"""Free Music Archive：以 CC 授权为主的免费音乐库。

musicdl 解析的是站内搜索结果里的 `data-track-info` JSON，这里沿用同样的思路，
但只依赖标准库（正则 + json），不引入 BeautifulSoup：

- 搜索页每一行都带一个单引号包裹的 JSON，够拿到 id / 标题 / 作者 / 播放地址；
- 真正的音频直链（fileUrl）在曲目页，所以留到下载时再解析，和项目里
  「下载时才取真实地址」的约定一致。

注意：FMA 上不同曲目的许可并不相同，有的禁止商用或改编，界面与 README 里都
只做提示，最终以曲目页的许可声明为准。
"""

from __future__ import annotations

import html
import json
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from ..http import fetch
from ..models import AudioTarget, Track
from ..quality import LOSSLESS_EXTS, normalize_ext
from ..textutils import clean_text
from .base import MusicSource, SourceError

_SEARCH = "https://freemusicarchive.org/search"
_HOMEPAGE = "https://freemusicarchive.org"
_REFERER = _HOMEPAGE + "/"

# 行内 JSON 用单引号包起来，值里可能出现转义字符
_INFO_RE = re.compile(r"data-track-info='((?:[^'\\]|\\.)*)'")
_CLOCK_RE = re.compile(r"\b(\d{1,2}):([0-5]\d)\b")
_IMAGE_RE = re.compile(r'src="(https://freemusicarchive\.org/image/\?[^"]+)"')
# 站点会把 /image/ 接口的图转成 WebP，原图放在 files 子域，按 file= 参数拼回去
_ORIGINAL_BASE = "https://files.freemusicarchive.org/storage-freemusicarchive-org/"


def parse_search_page(markup: str, limit: int) -> list[Track]:
    """把搜索结果页拆成 Track；行尾的 mm:ss 就是曲目时长。"""
    matches = list(_INFO_RE.finditer(markup or ""))
    tracks: list[Track] = []
    for index, match in enumerate(matches):
        if len(tracks) >= limit:
            break
        try:
            item = json.loads(html.unescape(match.group(1)))
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(item, dict) or not item.get("id") or not item.get("url"):
            continue

        tail_end = matches[index + 1].start() if index + 1 < len(matches) else match.end() + 800
        clock = _CLOCK_RE.search(markup[match.end() : tail_end])
        duration = int(clock.group(1)) * 60 + int(clock.group(2)) if clock else 0

        tracks.append(
            Track(
                source="fma",
                source_id=str(item["id"]),
                title=clean_text(item.get("title"), "未知曲目"),
                artists=[clean_text(item.get("artistName"), "Free Music Archive")],
                album="",
                duration=duration,
                cover_url="",
                qualities=["320k", "128k"],
                extra={
                    "page": str(item["url"]),
                    "playback": str(item.get("playbackUrl") or ""),
                },
            )
        )
    return tracks


def extract_track_info(markup: str, track_id: str) -> dict[str, Any]:
    """从曲目页取回带 fileUrl 的那条 JSON。"""
    fallback: dict[str, Any] = {}
    for match in _INFO_RE.finditer(markup or ""):
        try:
            item = json.loads(html.unescape(match.group(1)))
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(item, dict):
            continue
        if str(item.get("id")) == str(track_id):
            return item
        if not fallback and item.get("fileUrl"):
            fallback = item
    return fallback


def extract_cover_url(markup: str) -> str:
    """从曲目页取封面：优先原始文件，拿不到再用 /image/ 接口。"""
    match = _IMAGE_RE.search(markup or "")
    if not match:
        return ""
    url = html.unescape(match.group(1))
    files = parse_qs(urlparse(url).query).get("file") or []
    if files and files[0].startswith("images/"):
        return _ORIGINAL_BASE + files[0]
    return url


def build_target(info: dict[str, Any]) -> AudioTarget:
    url = str(info.get("fileUrl") or "")
    if not url.startswith("http"):
        raise SourceError("Free Music Archive 这首没有公开下载文件")
    path = url.split("?", 1)[0]
    ext = normalize_ext(path.rsplit(".", 1)[-1]) if "." in path else "mp3"
    if ext in LOSSLESS_EXTS:
        quality, bitrate = "flac", 900
    elif ext == "mp3":
        quality, bitrate = "320k", 320
    else:
        quality, bitrate = "192k", 192
    return AudioTarget(
        url=url,
        ext=ext,
        bitrate=bitrate,
        quality=quality,
        provider="Free Music Archive · 直链",
        headers={"Referer": _REFERER},
    )


class FreeMusicArchiveSource(MusicSource):
    key = "fma"
    name = "自由音乐档案"
    short = "FMA"
    accent = "#2f6f4f"
    default_enabled = True
    supports_lossless = True
    note = (
        "CC 授权免费音乐，多为 320K，部分曲目有无损；"
        "许可逐首不同，下载前请核对"
    )
    homepage = _HOMEPAGE

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        keyword = (keyword or "").strip()
        if not keyword:
            return []
        try:
            response = await fetch(
                client,
                "GET",
                _SEARCH,
                params={"quicksearch": keyword, "pageSize": str(max(limit, 6)), "page": "1"},
                headers={"Referer": _REFERER},
                timeout=15.0,
            )
        except Exception as exc:
            raise SourceError(f"Free Music Archive 搜索失败：{exc}") from exc
        if response.status_code >= 400:
            raise SourceError(f"Free Music Archive 返回 HTTP {response.status_code}")
        return parse_search_page(response.text, limit)

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        page = str(track.extra.get("page") or "")
        if not page.startswith("http"):
            raise SourceError("Free Music Archive 缺少曲目页地址")
        try:
            response = await fetch(
                client,
                "GET",
                page,
                headers={"Referer": _REFERER},
                timeout=15.0,
            )
        except Exception as exc:
            raise SourceError(f"Free Music Archive 解析失败：{exc}") from exc
        if response.status_code >= 400:
            raise SourceError(f"Free Music Archive 曲目页返回 HTTP {response.status_code}")
        if not track.cover_url:
            # 曲目页才带封面；解析直链时顺手补上，下载流程随后会一起存下来
            cover = extract_cover_url(response.text)
            if cover:
                track.cover_url = cover
        return build_target(extract_track_info(response.text, track.source_id))
