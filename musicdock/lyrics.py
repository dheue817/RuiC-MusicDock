"""歌词：优先用歌曲所在音源，缺失时用网易云按标题+时长兜底匹配。"""

from __future__ import annotations

import time

import httpx

from .models import LyricResult, Track
from .sources import get_source
from .sources.netease import NeteaseSource
from .textutils import normalize_for_match

_netease = NeteaseSource()


class LyricsService:
    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, dict]] = {}
        self._ttl = 6 * 3600

    async def get(self, client: httpx.AsyncClient, track: Track) -> dict:
        cached = self._cache.get(track.uid)
        if cached and time.time() - cached[0] < self._ttl:
            return cached[1]

        result: LyricResult | None = None
        source = None
        try:
            source = get_source(track.source)
            result = await source.lyrics(client, track)
        except Exception:
            result = None

        matched = False
        if (not result or not result.has_content) and track.source != "netease":
            fallback = await self._match_netease(client, track)
            if fallback and fallback.has_content:
                result = fallback
                matched = True

        payload = {
            "lrc": result.lrc if result else "",
            "translated": result.translated if result else "",
            "source": (result.source if result else "") or "",
            "matched": matched,
        }
        self._cache[track.uid] = (time.time(), payload)
        return payload

    async def _match_netease(
        self, client: httpx.AsyncClient, track: Track
    ) -> LyricResult | None:
        """跨音源找歌词：标题必须对得上，时长最多差 8 秒。"""
        keyword = f"{track.title} {track.artists[0] if track.artists else ''}".strip()
        try:
            candidates = await _netease.search(client, keyword, 4)
        except Exception:
            return None
        target = normalize_for_match(track.title)
        for candidate in candidates:
            if normalize_for_match(candidate.title) != target:
                continue
            if track.duration and candidate.duration:
                if abs(track.duration - candidate.duration) > 8:
                    continue
            try:
                return await _netease.lyrics(client, candidate)
            except Exception:
                continue
        return None
