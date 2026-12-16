"""5sing（中国原创音乐基地）：原创、翻唱与伴奏。

搜索结果的 `typeEname` 决定取地址时用哪个类型（yc 原创 / fc 翻唱 / bz 伴奏），
下载地址接口会同时给出 sq/hq/lq 三档，取最高的一档。
"""

from __future__ import annotations

import httpx

from ..http import FetchError, fetch, parse_json
from ..models import AudioTarget, LyricResult, Track
from ..quality import quality_from
from ..textutils import clean_text
from .base import MusicSource, SourceError

_SEARCH = "http://search.5sing.kugou.com/home/json"
_URL = "http://mobileapi.5sing.kugou.com/song/getSongUrl"
_INFO = "http://mobileapi.5sing.kugou.com/song/newget"


class FiveSingSource(MusicSource):
    key = "5sing"
    name = "5sing 原创音乐"
    short = "5sing"
    accent = "#8d6bd8"
    default_enabled = True
    supports_lossless = False
    note = "原创/翻唱/伴奏，无需登录；音质以 UP 主上传为准"
    homepage = "https://5sing.kugou.com"

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        response = await fetch(
            client,
            "GET",
            _SEARCH,
            params={
                "keyword": keyword,
                "sort": "1",
                "page": "1",
                "filter": "0",
                "type": "0",
            },
            headers={"Referer": "http://5sing.kugou.com/"},
            timeout=10.0,
        )
        if response.status_code >= 400:
            raise SourceError(f"5sing 搜索失败（HTTP {response.status_code}）")
        payload = parse_json(response.text)
        items = payload.get("list") or []
        tracks: list[Track] = []
        for item in items[:limit]:
            if not isinstance(item, dict) or not item.get("songId"):
                continue
            song_type = str(item.get("typeEname") or "yc")
            ext = str(item.get("ext") or "mp3").lower()
            qualities = ["320k", "128k"] if ext in {"mp3", "flac", "wav"} else ["128k"]
            tracks.append(
                Track(
                    source=self.key,
                    source_id=f"{item['songId']}:{song_type}",
                    title=clean_text(item.get("songName")),
                    artists=[clean_text(item.get("singer"), "未知歌手")],
                    album=clean_text(item.get("typeName") or ""),
                    duration=0,
                    cover_url="",
                    qualities=qualities,
                    extra={
                        "song_id": str(item["songId"]),
                        "song_type": song_type,
                        "type_name": item.get("typeName"),
                    },
                )
            )
        return tracks

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        song_id = str(track.extra.get("song_id") or track.source_id.split(":")[0])
        song_type = str(track.extra.get("song_type") or "yc")
        try:
            response = await fetch(
                client,
                "GET",
                _URL,
                params={"songid": song_id, "songtype": song_type},
                timeout=10.0,
            )
            payload = parse_json(response.text)
        except (FetchError, ValueError) as exc:
            raise SourceError(f"5sing 解析失败：{exc}") from exc
        data = payload.get("data") or {}
        if not isinstance(data, dict):
            raise SourceError("5sing 没有返回可用的下载地址")

        for key, fallback_quality in (
            ("squrl", "320k"),
            ("hqurl", "320k"),
            ("lqurl", "128k"),
        ):
            url = str(data.get(key) or data.get(f"{key}_backup") or "")
            if not url.startswith("http"):
                continue
            ext = str(data.get(f"{key[:-3]}ext") or url.rsplit(".", 1)[-1] or "mp3").lower()
            bitrate = 320 if key in {"squrl", "hqurl"} else 128
            return AudioTarget(
                url=url,
                ext=ext,
                bitrate=bitrate,
                quality=quality_from(ext, bitrate),
                size=int(data.get(f"{key[:-3]}size") or 0),
                provider="5sing · 公开接口",
            )
        raise SourceError("5sing 这首没有公开下载地址")

    async def lyrics(
        self, client: httpx.AsyncClient, track: Track
    ) -> LyricResult | None:
        song_id = str(track.extra.get("song_id") or track.source_id.split(":")[0])
        song_type = str(track.extra.get("song_type") or "yc")
        try:
            response = await fetch(
                client,
                "GET",
                _INFO,
                params={"songid": song_id, "songtype": song_type, "songfields": "", "userfields": ""},
                timeout=10.0,
            )
            payload = parse_json(response.text)
            data = payload.get("data") or {}
            lrc = str(data.get("dynamicWords") or "").replace("\r", "")
        except (FetchError, ValueError):
            return None
        return LyricResult(lrc=lrc, source="5sing") if lrc.strip() else None
