"""Audius：去中心化免费音乐平台，公开 API，无需登录。"""

from __future__ import annotations

import httpx

from ..http import FetchError, dig, fetch_json
from ..models import AudioTarget, Track
from .base import MusicSource, SourceError

_API = "https://api.audius.co/v1"
_APP = "MusicDock"


class AudiusSource(MusicSource):
    key = "audius"
    name = "Audius"
    short = "Audius"
    accent = "#7f5af0"
    default_enabled = True
    supports_lossless = False
    note = "免费独立音乐，公开 API；下载为平台提供的 MP3 流"
    homepage = "https://audius.co"

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        try:
            payload = await fetch_json(
                client,
                "GET",
                f"{_API}/tracks/search",
                params={"query": keyword, "limit": str(limit), "app_name": _APP},
                timeout=12.0,
            )
        except FetchError as exc:
            raise SourceError(f"Audius 搜索失败：{exc}") from exc
        rows = payload.get("data") or []
        tracks: list[Track] = []
        for item in rows:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            if item.get("is_streamable") is False:
                continue
            artwork = item.get("artwork") or {}
            cover = (
                artwork.get("480x480")
                or artwork.get("1000x1000")
                or artwork.get("150x150")
                or ""
            )
            tracks.append(
                Track(
                    source=self.key,
                    source_id=str(item["id"]),
                    title=str(item.get("title") or "未知曲目"),
                    artists=[str(dig(item, "user", "name", default="Audius 音乐人"))],
                    album=str(item.get("genre") or "Audius"),
                    duration=int(float(item.get("duration") or 0)),
                    cover_url=str(cover),
                    qualities=["320k", "128k"],
                    extra={"permalink": item.get("permalink")},
                )
            )
        return tracks

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        url = f"{_API}/tracks/{track.source_id}/stream?app_name={_APP}"
        return AudioTarget(
            url=url,
            ext="mp3",
            bitrate=320,
            quality="320k",
            provider="Audius · 公开流",
        )
