"""酷我音乐：公开搜索与移动端播放地址。

酷我网页的搜索接口返回的是带单引号的伪 JSON，这里用宽松解析处理。
播放地址由 mobi 接口给出，不需要登录；320K 通常可用，FLAC 视曲库而定。
"""

from __future__ import annotations

import re

import httpx

from ..http import FetchError, dig, fetch, parse_json
from ..models import AudioTarget, LyricResult, Track
from ..quality import quality_from
from ..textutils import clean_text
from .base import MusicSource, SourceError

_SEARCH = "http://search.kuwo.cn/r.s"
_URL = "http://mobi.kuwo.cn/mobi.s"
_LYRIC = "https://m.kuwo.cn/newh5/singles/songinfoandlrc"
_SOURCE_APP = "kwplayer_ar_5.1.0.0_B_jiakong_vh.apk"


def _kuwo_text(value: object) -> str:
    """酷我接口偶尔返回字面量 \\u0026 和 HTML 实体。"""
    text = str(value or "")
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda match: chr(int(match.group(1), 16)), text)
    text = text.replace("\\&", "&").replace("\\/", "/")
    return clean_text(text)


class KuwoSource(MusicSource):
    key = "kuwo"
    name = "酷我音乐"
    short = "酷我"
    accent = "#f0a03c"
    default_enabled = True
    supports_lossless = False
    note = "320K 直连稳定，FLAC 视曲库；带歌词与歌单"
    homepage = "https://www.kuwo.cn"

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        response = await fetch(
            client,
            "GET",
            _SEARCH,
            params={
                "all": keyword,
                "ft": "music",
                "itemset": "web_2013",
                "client": "kt",
                "pn": "0",
                "rn": str(limit),
                "rformat": "json",
                "encoding": "utf8",
            },
            headers={"Referer": "http://www.kuwo.cn/"},
            timeout=10.0,
        )
        if response.status_code >= 400:
            raise SourceError(f"酷我搜索失败（HTTP {response.status_code}）")
        payload = parse_json(response.text)
        items = payload.get("abslist") or payload.get("musiclist") or []
        tracks: list[Track] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            song_id = str(item.get("DC_TARGETID") or item.get("MUSICRID") or "").replace(
                "MUSIC_", ""
            )
            if not song_id:
                continue
            formats = str(item.get("FORMATS") or "")
            if "FLAC" in formats.upper():
                qualities = ["flac", "320k", "128k"]
            elif "MUS3" in formats or "MP3H" in formats or "MP3320" in formats:
                qualities = ["320k", "128k"]
            else:
                qualities = ["128k"]
            pic = str(item.get("web_albumpic_short") or item.get("PICPATH") or "")
            if pic and not pic.startswith("http"):
                pic = "https://img1.kuwo.cn/star/albumcover/" + pic.lstrip("/")
            tracks.append(
                Track(
                    source=self.key,
                    source_id=song_id,
                    title=_kuwo_text(item.get("SONGNAME") or item.get("NAME") or "未知曲目"),
                    artists=[_kuwo_text(item.get("ARTIST") or "未知艺术家")],
                    album=_kuwo_text(item.get("ALBUM") or ""),
                    duration=int(item.get("DURATION") or 0),
                    cover_url=pic,
                    qualities=qualities,
                    extra={"formats": formats, "rid": song_id},
                )
            )
        return tracks

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        attempts = ["2000kflac", "320kmp3", "128kmp3"] if prefer_lossless else ["320kmp3", "128kmp3"]
        last_error = ""
        for br in attempts:
            try:
                target = await self._convert(client, track.source_id, br)
            except (FetchError, SourceError) as exc:
                last_error = str(exc)
                continue
            if target:
                if br == "2000kflac" and target.quality != "flac":
                    continue
                return target
        if prefer_lossless:
            # 有些曲目没有无损，退一步给 320K，而不是直接失败
            try:
                target = await self._convert(client, track.source_id, "320kmp3")
                if target:
                    return target
            except (FetchError, SourceError) as exc:
                last_error = str(exc)
        raise SourceError(last_error or "酷我暂时没有取到可播放的地址")

    async def _convert(
        self, client: httpx.AsyncClient, song_id: str, br: str
    ) -> AudioTarget | None:
        response = await fetch(
            client,
            "GET",
            _URL,
            params={
                "f": "web",
                "source": _SOURCE_APP,
                "type": "convert_url_with_sign",
                "br": br,
                "rid": song_id,
            },
            headers={"User-Agent": "okhttp/3.10.0"},
            timeout=10.0,
        )
        if response.status_code >= 400:
            raise SourceError(f"酷我解析失败（HTTP {response.status_code}）")
        payload = parse_json(response.text)
        data = payload.get("data") or {}
        url = str(data.get("url") or "")
        if not url.startswith("http"):
            return None
        fmt = str(data.get("format") or "mp3").lower()
        bitrate = int(float(data.get("bitrate") or 0))
        # 酷我偶尔返回 mgg 这类容器标记，实际内容仍是 mp3；统一成可播放扩展名
        if fmt not in {"mp3", "flac", "m4a", "aac", "ogg", "wav", "wma"}:
            fmt = "flac" if "flac" in url.lower() else "mp3"
        if bitrate > 1000:
            bitrate = 320 if fmt == "mp3" else 0
        quality = quality_from(fmt, bitrate)
        return AudioTarget(
            url=url,
            ext=fmt,
            bitrate=bitrate,
            quality=quality,
            provider="酷我 · 移动端公开接口",
        )

    async def lyrics(
        self, client: httpx.AsyncClient, track: Track
    ) -> LyricResult | None:
        try:
            payload = await fetch(
                client,
                "GET",
                _LYRIC,
                params={"musicId": track.source_id},
                headers={"Referer": f"https://m.kuwo.cn/yinyue/{track.source_id}"},
                timeout=10.0,
            )
            data = parse_json(payload.text).get("data") or {}
        except (FetchError, SourceError):
            return None
        lines = data.get("lrclist") or []
        if not lines:
            return None
        rendered = []
        for line in lines:
            try:
                seconds = float(line.get("time") or 0)
                text = str(line.get("line") or "").strip()
            except (TypeError, ValueError):
                continue
            minutes, sec = divmod(seconds, 60)
            rendered.append(f"[{int(minutes):02d}:{sec:05.2f}]{text}")
        lrc = "\n".join(rendered)
        return LyricResult(lrc=lrc, source="酷我音乐") if lrc.strip() else None
