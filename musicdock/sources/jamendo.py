"""Jamendo：以 CC 授权为主的独立音乐平台。

musicdl 走的是 Jamendo 官方 API（需要 client_id），这里改用站点自己的公开接口：
搜索 `/api/search`、取流 `/api/tracks`，两者只要带一个按路径现算的
`x-jam-call` 签名就能用，不需要注册开发者账号，也不用登录。

平台对外提供的是 128–160kbps 的 VBR 流，不是无损；下载完成前仍会走
下载管理器的完整文件校验，不会把试听片段收进曲库。
"""

from __future__ import annotations

import hashlib
import random
from typing import Any

import httpx

from ..http import FetchError, fetch_json, parse_duration
from ..models import AudioTarget, Track
from ..textutils import clean_text
from .base import MusicSource, SourceError

_API = "https://www.jamendo.com/api"
_HOMEPAGE = "https://www.jamendo.com"
_HEADERS = {
    "referer": "https://www.jamendo.com/search",
    "x-jam-version": "4rkl5f",
    "x-requested-with": "XMLHttpRequest",
    "accept": "application/json, text/plain, */*",
}

# 站点按音流格式给的档位：mp32 是平台最常用的免费流，其余为回落项。
_STREAM_ORDER = (
    ("download", "mp3"),
    ("stream", "mp32"),
    ("stream", "mp3"),
    ("download", "ogg"),
    ("stream", "ogg"),
)


def call_token(path: str) -> str:
    """站点接口要求的 x-jam-call：sha1(路径 + 随机数)*随机数~。"""
    nonce = f"{random.random()}"
    digest = hashlib.sha1((path + nonce).encode("utf-8")).hexdigest()
    return f"${digest}*{nonce}~"


def headers_for(path: str) -> dict[str, str]:
    return {**_HEADERS, "x-jam-call": call_token(path)}


def cover_url(item: dict[str, Any]) -> str:
    """封面按 big → small 的顺序取最大可用尺寸。"""
    cover = item.get("cover") or {}
    for group in ("big", "small"):
        sizes = cover.get(group) or {}
        if not isinstance(sizes, dict):
            continue
        for size in ("size600", "size400", "size300", "size200", "size175", "size150"):
            url = sizes.get(size)
            if url:
                return str(url)
    return ""


def pick_stream(payload: Any) -> dict[str, Any] | None:
    """从 /api/tracks 的返回里挑一条可下载音流。"""
    item = payload[0] if isinstance(payload, list) and payload else payload
    if not isinstance(item, dict):
        return None
    for kind, key in _STREAM_ORDER:
        block = item.get(kind) or {}
        url = block.get(key) if isinstance(block, dict) else ""
        if isinstance(url, str) and url.startswith("http"):
            ext = "ogg" if key == "ogg" else "mp3"
            return {
                "url": url,
                "ext": ext,
                # 平台的免费 MP3 流实测约 150kbps VBR，按现有四档归到 128K。
                "quality": "128k",
                "bitrate": 160 if ext == "mp3" else 96,
                "is_download": kind == "download",
            }
    return None


class JamendoSource(MusicSource):
    key = "jamendo"
    name = "Jamendo"
    short = "Jamendo"
    accent = "#f5a524"
    default_enabled = True
    supports_lossless = False
    note = "CC 授权独立音乐，无需 client_id；免费流约 128–160kbps，可下载整首"
    homepage = _HOMEPAGE

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        keyword = (keyword or "").strip()
        if not keyword:
            return []
        try:
            payload = await fetch_json(
                client,
                "GET",
                f"{_API}/search",
                params={
                    "query": keyword,
                    "type": "track",
                    "limit": str(limit),
                    "identities": "www",
                    "offset": "0",
                },
                headers=headers_for("/api/search"),
                timeout=12.0,
            )
        except FetchError as exc:
            raise SourceError(f"Jamendo 搜索失败：{exc}") from exc
        if not isinstance(payload, list):
            return []

        tracks: list[Track] = []
        for item in payload[:limit]:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            tracks.append(
                Track(
                    source=self.key,
                    source_id=str(item["id"]),
                    title=clean_text(item.get("name"), "未知曲目"),
                    artists=[clean_text((item.get("artist") or {}).get("name"), "Jamendo 音乐人")],
                    album=clean_text((item.get("album") or {}).get("name"), ""),
                    duration=parse_duration(item.get("duration")),
                    cover_url=cover_url(item),
                    qualities=["128k"],
                    extra={
                        "license": item.get("licenseCC") or "",
                        "page": f"{_HOMEPAGE}/track/{item['id']}",
                    },
                )
            )
        return tracks

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        try:
            payload = await fetch_json(
                client,
                "GET",
                f"{_API}/tracks",
                params={"id[]": track.source_id},
                headers=headers_for("/api/tracks"),
                timeout=12.0,
            )
        except FetchError as exc:
            raise SourceError(f"Jamendo 取流失败：{exc}") from exc

        stream = pick_stream(payload)
        if not stream:
            raise SourceError("Jamendo 这首没有公开可下载的音流")
        return AudioTarget(
            url=stream["url"],
            ext=stream["ext"],
            bitrate=stream["bitrate"],
            quality=stream["quality"],
            provider="Jamendo · 公开下载流",
            headers={"Referer": _HOMEPAGE + "/"},
        )
