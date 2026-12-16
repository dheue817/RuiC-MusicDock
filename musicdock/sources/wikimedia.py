"""维基共享资源：公有领域 / CC 授权的音频，全部直链，无需登录。"""

from __future__ import annotations

from urllib.parse import urlparse

import httpx

from ..http import FetchError, dig, fetch_json
from ..models import AudioTarget, Track
from ..quality import ext_from_mime, normalize_ext
from ..textutils import clean_text
from .base import MusicSource, SourceError

_API = "https://commons.wikimedia.org/w/api.php"


class WikimediaSource(MusicSource):
    key = "wikimedia"
    name = "维基共享资源"
    short = "Wikimedia"
    accent = "#6b7d8f"
    default_enabled = True
    supports_lossless = True
    note = "公有领域与 CC 授权音频，含 FLAC/OGG 原文件"
    homepage = "https://commons.wikimedia.org"

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        try:
            payload = await fetch_json(
                client,
                "GET",
                _API,
                params={
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": f"filetype:audio {keyword}",
                    "gsrnamespace": "6",
                    "gsrlimit": str(limit),
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime|extmetadata|dimensions",
                    "iiextmetadatafilter": "Artist|LicenseShortName|ImageDescription",
                },
                timeout=12.0,
            )
        except FetchError as exc:
            raise SourceError(f"维基共享资源搜索失败：{exc}") from exc
        pages = list((dig(payload, "query", "pages", default={}) or {}).values())
        pages.sort(key=lambda page: page.get("index", 999))
        tracks: list[Track] = []
        for page in pages:
            info = (page.get("imageinfo") or [{}])[0]
            url = str(info.get("url") or "")
            mime = str(info.get("mime") or "")
            if not url.startswith("http"):
                continue
            # 维基的 OGG 有时标成 application/ogg
            if not (mime.startswith("audio/") or mime == "application/ogg"):
                continue
            url_path = urlparse(url).path
            ext = normalize_ext(url_path.rsplit(".", 1)[-1]) if "." in url_path else ext_from_mime(mime)
            if ext not in {"flac", "wav", "ogg", "mp3", "m4a", "aiff"}:
                ext = ext_from_mime(mime)
            title = str(page.get("title") or "未知音频")
            title = title.removeprefix("File:").rsplit(".", 1)[0].replace("_", " ")
            meta = info.get("extmetadata") or {}
            artist = clean_text(str(dig(meta, "Artist", "value", default="")), "Wikimedia Commons")
            qualities = ["flac", "320k"] if ext in {"flac", "wav", "aiff"} else (
                ["320k", "128k"] if ext == "mp3" else ["128k"]
            )
            tracks.append(
                Track(
                    source=self.key,
                    source_id=str(page.get("pageid")),
                    title=clean_text(title, "未知音频"),
                    artists=[artist],
                    album="Wikimedia Commons",
                    duration=int(float(info.get("duration") or 0)),
                    cover_url="",
                    qualities=qualities,
                    extra={
                        "url": url,
                        "mime": mime,
                        "license": str(dig(meta, "LicenseShortName", "value", default="")),
                        "page": f"https://commons.wikimedia.org/?curid={page.get('pageid')}",
                    },
                )
            )
        return tracks

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        url = str(track.extra.get("url") or "")
        if not url.startswith("http"):
            raise SourceError("维基共享资源没有可用直链")
        url_path = urlparse(url).path
        ext = normalize_ext(url_path.rsplit(".", 1)[-1]) if "." in url_path else "ogg"
        quality = "flac" if ext in {"flac", "wav", "aiff"} else ("320k" if ext == "mp3" else "128k")
        return AudioTarget(
            url=url,
            ext=ext,
            bitrate=900 if quality == "flac" else (320 if quality == "320k" else 128),
            quality=quality,
            provider="维基共享资源 · 直链",
        )
