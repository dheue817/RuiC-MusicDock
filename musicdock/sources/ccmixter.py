"""ccMixter：以 CC 授权为主的混音/采样社区，提供 MP3 与 FLAC 直链。

注意：站内素材多为「署名-非商业」授权，下载后请遵守对应许可。
"""

from __future__ import annotations

import httpx

from ..http import FetchError, fetch_json, parse_duration
from ..models import AudioTarget, Track
from .base import MusicSource, SourceError

_API = "https://ccmixter.org/api/query"


class CCMixterSource(MusicSource):
    key = "ccmixter"
    name = "ccMixter"
    short = "ccMixter"
    accent = "#2aa889"
    default_enabled = True
    supports_lossless = True
    note = "CC 授权音乐，含 FLAC 直链；注意每首曲目的许可条款"
    homepage = "https://ccmixter.org"

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        try:
            payload = await fetch_json(
                client,
                "GET",
                _API,
                params={"f": "json", "search": keyword, "limit": str(limit)},
                timeout=12.0,
            )
        except FetchError as exc:
            raise SourceError(f"ccMixter 搜索失败：{exc}") from exc
        if not isinstance(payload, list):
            return []
        tracks: list[Track] = []
        for item in payload:
            files = self._pick_files(item.get("files") or [])
            if not files:
                continue
            has_flac = any(f["ext"] == "flac" for f in files)
            first = files[0]
            tracks.append(
                Track(
                    source=self.key,
                    source_id=str(item.get("upload_id")),
                    title=str(item.get("upload_name") or "未知曲目"),
                    artists=[str(item.get("user_name") or "ccMixter")],
                    album="ccMixter",
                    duration=first["duration"],
                    cover_url="",
                    qualities=(["flac", "320k"] if has_flac else ["320k"]),
                    extra={
                        "files": files,
                        "license": item.get("license_name") or "",
                        "page": item.get("file_page_url") or "",
                    },
                )
            )
        return tracks

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        files = track.extra.get("files") or []
        chosen = None
        if prefer_lossless:
            chosen = next((f for f in files if f["ext"] == "flac"), None)
        if not chosen:
            chosen = next((f for f in files if f["ext"] == "mp3"), None)
        if not chosen and files:
            chosen = files[0]
        if not chosen:
            raise SourceError("ccMixter 这首没有可下载文件")
        return AudioTarget(
            url=chosen["url"],
            ext=chosen["ext"],
            bitrate=900 if chosen["ext"] == "flac" else 320,
            quality="flac" if chosen["ext"] == "flac" else "320k",
            size=chosen.get("size") or 0,
            provider="ccMixter · 直链",
            headers={"Referer": "https://ccmixter.org/"},
        )

    @staticmethod
    def _pick_files(raw_files: list) -> list[dict]:
        files: list[dict] = []
        for item in raw_files:
            if not isinstance(item, dict):
                continue
            url = str(item.get("download_url") or "")
            info = item.get("file_format_info") or {}
            ext = str(info.get("default-ext") or "").lower()
            if not ext:
                ext = str(item.get("file_name") or "").rsplit(".", 1)[-1].lower()
            if not url.startswith("http") or ext not in {"mp3", "flac", "ogg", "wav", "m4a"}:
                continue
            files.append(
                {
                    "url": url,
                    "ext": ext,
                    "name": item.get("file_name") or "",
                    "size": int(item.get("file_rawsize") or 0),
                    "duration": parse_duration(info.get("ps")),
                }
            )
        files.sort(key=lambda f: 0 if f["ext"] == "flac" else 1)
        return files
