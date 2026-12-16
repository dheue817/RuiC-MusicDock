"""酷狗音乐：公开搜索接口 + 移动端播放地址。

酷狗对未登录用户的限制比网易云/酷我严格，很多曲目直接提示需要付费。
这里只返回真正拿得到的地址，拿不到就明确告诉用户，不做无效重试。
"""

from __future__ import annotations

import httpx

from ..http import FetchError, dig, fetch, parse_json
from ..models import AudioTarget, Track
from .base import MusicSource, SourceError

_SEARCH = "https://songsearch.kugou.com/song_search_v2"
_PLAY = "http://m.kugou.com/app/i/getSongInfo.php"


class KugouSource(MusicSource):
    key = "kugou"
    name = "酷狗音乐"
    short = "酷狗"
    accent = "#4a90e2"
    default_enabled = False
    supports_lossless = True
    note = "搜索可用；未登录大多只能拿到免费曲目，付费曲会明确提示"
    homepage = "https://www.kugou.com"

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        response = await fetch(
            client,
            "GET",
            _SEARCH,
            params={
                "keyword": keyword,
                "page": "1",
                "pagesize": str(limit),
                "platform": "WebFilter",
                "userid": "-1",
                "clientver": "2000",
                "iscorrection": "1",
                "privilege_filter": "0",
                "filter": "10",
                "token": "",
                "appid": "1014",
                "signature": "",
            },
            timeout=10.0,
        )
        if response.status_code >= 400:
            raise SourceError(f"酷狗搜索失败（HTTP {response.status_code}）")
        payload = parse_json(response.text)
        items = dig(payload, "data", "lists", default=[]) or []
        tracks: list[Track] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            file_hash = str(item.get("FileHash") or item.get("EMixSongID") or "")
            if not file_hash:
                continue
            has_sq = bool(item.get("SQFileHash")) or int(item.get("SQPrivilege") or 0) >= 5
            has_hq = bool(item.get("HQFileHash")) or int(item.get("HQPrivilege") or 0) >= 5
            if has_sq:
                qualities = ["flac", "320k", "128k"]
            elif has_hq:
                qualities = ["320k", "128k"]
            else:
                qualities = ["128k"]
            image = str(item.get("Image") or "")
            if image.startswith("//"):
                image = "https:" + image
            tracks.append(
                Track(
                    source=self.key,
                    source_id=file_hash,
                    title=str(item.get("SongName") or "未知曲目"),
                    artists=[str(item.get("SingerName") or "未知艺术家")],
                    album=str(item.get("AlbumName") or ""),
                    duration=int(item.get("Duration") or 0),
                    cover_url=image,
                    qualities=qualities,
                    extra={
                        "hash": file_hash,
                        "album_id": item.get("AlbumID"),
                        "sq_hash": item.get("SQFileHash"),
                        "hq_hash": item.get("HQFileHash"),
                    },
                )
            )
        return tracks

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        try:
            response = await fetch(
                client,
                "GET",
                _PLAY,
                params={"cmd": "playInfo", "hash": track.source_id},
                headers={"Referer": "https://m.kugou.com/"},
                timeout=10.0,
            )
            payload = parse_json(response.text)
        except (FetchError, ValueError) as exc:
            raise SourceError(f"酷狗解析失败：{exc}") from exc
        url = str(payload.get("url") or "")
        if not url.startswith("http"):
            reason = str(payload.get("error") or "该曲目没有公开播放地址（可能需要会员）")
            raise SourceError(f"酷狗音乐：{reason}")
        ext = str(payload.get("extName") or "mp3").lower()
        bitrate = int(payload.get("bitRate") or 0)
        return AudioTarget(
            url=url,
            ext=ext,
            bitrate=bitrate,
            quality="128k" if bitrate <= 128 else "320k",
            size=int(payload.get("fileSize") or 0),
            provider="酷狗 · 移动端公开接口",
        )
