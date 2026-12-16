"""网易云音乐：官方公开搜索/歌词接口 + 无损镜像增强。

下载优先级：
1. 公开聚合镜像的 FLAC（无需登录）
2. 官方播放地址接口的 320K MP3
3. 官方外链播放地址的 128K MP3
"""

from __future__ import annotations

import httpx

from ..http import FetchError, dig, fetch, fetch_json, probe_audio
from ..models import AudioTarget, LyricResult, Track
from ..quality import normalize_quality
from .base import MusicSource, SourceError
from .mirrors import mirror_available, resolve_netease_lossless

_SEARCH_API = "https://music.163.com/api/cloudsearch/pc"
_PLAYER_API = "https://music.163.com/api/song/enhance/player/url/v1"
_LYRIC_API = "https://music.163.com/api/song/lyric"
_OUTER = "https://music.163.com/song/media/outer/url?id={sid}.mp3"
_HEADERS = {"Referer": "https://music.163.com/"}


class NeteaseSource(MusicSource):
    key = "netease"
    name = "网易云音乐"
    short = "网易云"
    accent = "#e05252"
    default_enabled = True
    supports_lossless = True
    note = "支持无损 FLAC（公开镜像）与 320K；歌词、歌单齐全"
    homepage = "https://music.163.com"

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        response = await fetch(
            client,
            "POST",
            _SEARCH_API,
            data={"s": keyword, "type": "1", "limit": str(limit), "offset": "0"},
            headers=_HEADERS,
            timeout=10.0,
        )
        if response.status_code >= 400:
            raise SourceError(f"网易云搜索失败（HTTP {response.status_code}）")
        payload = await _json_or_error(response)
        songs = dig(payload, "result", "songs", default=[]) or []
        tracks: list[Track] = []
        for song in songs:
            if not isinstance(song, dict) or not song.get("id"):
                continue
            song_id = str(song["id"])
            artists = [
                str(a.get("name"))
                for a in (song.get("ar") or [])
                if isinstance(a, dict) and a.get("name")
            ]
            album = song.get("al") or {}
            cover = str(album.get("picUrl") or "")
            if cover and "?" not in cover:
                cover += "?param=240y240"
            maxbr = int(dig(song, "privilege", "maxbr", default=0) or 0)
            if maxbr >= 999000:
                qualities = ["flac", "320k", "128k"]
            elif maxbr >= 320000:
                qualities = ["320k", "128k"]
            else:
                qualities = ["128k"]
            tracks.append(
                Track(
                    source=self.key,
                    source_id=song_id,
                    title=str(song.get("name") or "未知曲目"),
                    artists=artists,
                    album=str(album.get("name") or ""),
                    duration=int(int(song.get("dt") or 0) / 1000),
                    cover_url=cover,
                    qualities=qualities,
                    extra={"fee": song.get("fee"), "maxbr": maxbr},
                )
            )
        return tracks

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        if prefer_lossless and mirror_available():
            mirror = await resolve_netease_lossless(client, track.source_id)
            if mirror:
                return mirror

        # 官方播放地址：未登录一般给到 320K；高档无地址时逐档降级重试
        for level in ("exhigh", "higher", "standard"):
            try:
                payload = await fetch_json(
                    client,
                    "POST",
                    _PLAYER_API,
                    params={"ids": f"[{track.source_id}]", "level": level, "encodeType": "mp3"},
                    data={
                        "ids": f"[{track.source_id}]",
                        "level": level,
                        "encodeType": "mp3",
                    },
                    headers=_HEADERS,
                    timeout=10.0,
                )
            except FetchError:
                continue
            item = dig(payload, "data", 0, default={}) or {}
            url = str(item.get("url") or "")
            if url.startswith("http"):
                return AudioTarget(
                    url=url,
                    ext="mp3",
                    bitrate=int(int(item.get("br") or 0) / 1000),
                    quality=normalize_quality(int(item.get("br") or 0) / 1000),
                    size=int(item.get("size") or 0),
                    provider="网易云 · 官方播放地址",
                )

        # 最后兜底：官方外链播放地址（128K，公开可访问）
        outer = _OUTER.format(sid=track.source_id)
        try:
            info = await probe_audio(client, outer, headers=_HEADERS)
            if info.get("ok"):
                return AudioTarget(
                    url=outer,
                    ext="mp3",
                    bitrate=128,
                    quality="128k",
                    size=int(info.get("size") or 0),
                    provider="网易云 · 外链播放地址",
                )
        except Exception:
            pass
        raise SourceError("这首在网易云暂时没有可公开访问的音频（可能需要会员）")

    async def lyrics(
        self, client: httpx.AsyncClient, track: Track
    ) -> LyricResult | None:
        try:
            payload = await fetch_json(
                client,
                "GET",
                _LYRIC_API,
                params={"id": track.source_id, "lv": "1", "kv": "1", "tv": "-1"},
                headers=_HEADERS,
                timeout=10.0,
            )
        except FetchError:
            return None
        lrc = str(dig(payload, "lrc", "lyric", default="") or "").replace("\r", "")
        translated = str(dig(payload, "tlyric", "lyric", default="") or "").replace("\r", "")
        if not lrc:
            return None
        return LyricResult(lrc=lrc, translated=translated, source="网易云音乐")


async def _json_or_error(response: httpx.Response):
    try:
        from ..http import parse_json

        return parse_json(response.text)
    except FetchError as exc:
        raise SourceError(f"网易云返回了无法解析的数据：{exc}") from exc
