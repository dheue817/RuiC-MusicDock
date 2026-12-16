"""互联网档案馆（Internet Archive）：公共版权、独立厂牌与现场录音。

archive.org 的检索是「条目级」的：一个条目可能是一首单曲，也可能是一整场
演唱会。这里在搜索阶段并发取回条目的文件清单，再按音质挑出可下载的音频文件，
把条目展开成曲目，保证前端拿到的仍然是「一首歌一条结果」。

全部是公开文件，不需要账号；国内网络通常要能连上 archive.org 才能用。
这个音源默认关闭，失败时只影响它自己。
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from typing import Any
from urllib.parse import quote

import httpx

from ..http import FetchError, dig, fetch_json, parse_duration
from ..models import AudioTarget, Track
from ..quality import LOSSLESS_EXTS, normalize_ext, quality_from
from ..textutils import clean_text
from .base import MusicSource, SourceError

_SEARCH = "https://archive.org/advancedsearch.php"
_METADATA = "https://archive.org/metadata/{identifier}"
_DOWNLOAD = "https://archive.org/download/{identifier}/{name}"
_COVER = "https://archive.org/services/img/{identifier}"
_COLLECTIONS = "netlabels OR audio_music OR 78rpm OR etree OR opensource_audio"

# 条目里的音频格式 → 排序权重（越小越优先），同一首只保留最高的一档
_FORMAT_RANK = {
    "flac": 0,
    "vbr mp3": 1,
    "mp3": 2,
    "128kbps mp3": 3,
    "ogg vorbis": 4,
    "aiff": 5,
    "64kbps mp3": 9,
}
_SKIP_HINTS = ("spectrogram", "__ia_thumb")
_SKIP_SUFFIXES = ("_sample", "-sample", "_preview", ".sample")

_CACHE_TTL = 900
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def normalize_files(files: list[Any]) -> list[dict[str, Any]]:
    """把条目文件清单压成「每首歌一条最高音质文件」。"""
    best: dict[str, dict[str, Any]] = {}
    for raw in files or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "")
        fmt = str(raw.get("format") or "").strip().lower()
        if not name or fmt not in _FORMAT_RANK or fmt == "64kbps mp3":
            continue
        lowered = name.lower()
        if any(hint in lowered for hint in _SKIP_HINTS):
            continue
        stem_lower = lowered.rsplit(".", 1)[0]
        if stem_lower.endswith(_SKIP_SUFFIXES):
            continue
        ext = normalize_ext(name.rsplit(".", 1)[-1]) if "." in name else "mp3"
        if ext not in LOSSLESS_EXTS and ext not in {"mp3", "ogg"}:
            continue
        stem = name.rsplit(".", 1)[0]
        size = int(raw.get("size") or 0)
        duration = parse_duration(raw.get("length"))
        # archive.org 不报码率，用文件大小和时长算一个，比按格式猜准
        bitrate = int(size * 8 / duration / 1000) if size and duration else 0
        item = {
            "name": name,
            "stem": stem,
            "ext": ext,
            "format": fmt,
            "rank": _FORMAT_RANK[fmt],
            "size": size,
            "duration": duration,
            "bitrate": bitrate,
            "title": clean_text(raw.get("title"), ""),
        }
        current = best.get(stem)
        if not current or item["rank"] < current["rank"]:
            best[stem] = item
    # 按文件名排序：条目里的序号就是专辑曲序，别让音质档位把顺序打散
    return sorted(best.values(), key=lambda item: item["name"])


def build_tracks(
    identifier: str,
    title: str,
    creator: str,
    files: list[dict[str, Any]],
    limit: int,
) -> list[Track]:
    tracks: list[Track] = []
    single = len(files) == 1
    for item in files[: max(1, limit)]:
        file_title = item["title"] or item["stem"].replace("_", " ")
        track_title = title if single else f"{title} · {file_title}" if title else file_title
        lossless = item["ext"] in LOSSLESS_EXTS
        quality = "flac" if lossless else quality_from(item["ext"], item["bitrate"] or 192)
        bitrate = 900 if lossless else (item["bitrate"] or 192)
        tracks.append(
            Track(
                source="internetarchive",
                source_id=f"{identifier}/{item['name']}",
                title=clean_text(track_title, "未知曲目"),
                artists=[creator or "Internet Archive"],
                album=clean_text(title, ""),
                duration=item["duration"],
                cover_url=_COVER.format(identifier=identifier),
                qualities=[quality],
                extra={
                    "identifier": identifier,
                    "file": item["name"],
                    "size": item["size"],
                    "quality": quality,
                    "bitrate": bitrate,
                    "page": f"https://archive.org/details/{identifier}",
                },
            )
        )
    return tracks


def _creator_text(value: Any) -> str:
    if isinstance(value, list):
        names = [clean_text(item, "") for item in value]
        return " / ".join(name for name in names if name)
    return clean_text(value, "")


_LUCENE_SPECIAL = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')


def _clean_keyword(keyword: str) -> str:
    """用户输入会拼进 Lucene 查询，按 Lucene 的规矩转义特殊字符。"""
    return _LUCENE_SPECIAL.sub(r"\\\1", (keyword or "").strip()) or "music"


class InternetArchiveSource(MusicSource):
    key = "internetarchive"
    name = "互联网档案馆"
    short = "Archive.org"
    accent = "#ff7a5c"
    default_enabled = False
    supports_lossless = True
    note = "公共版权 / 独立厂牌 / 现场录音，常有 FLAC；需能访问 archive.org"
    homepage = "https://archive.org"

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:
        keyword = (keyword or "").strip()
        if not keyword:
            return []
        query = (
            f"title:({_clean_keyword(keyword)}) AND mediatype:(audio) "
            f"AND collection:({_COLLECTIONS})"
        )
        rows = str(max(6, min(limit, 8)))
        try:
            payload = await fetch_json(
                client,
                "GET",
                _SEARCH,
                params=[
                    ("q", query),
                    ("fl[]", "identifier"),
                    ("fl[]", "title"),
                    ("fl[]", "creator"),
                    ("rows", rows),
                    ("page", "1"),
                    ("output", "json"),
                    ("sort[]", "downloads desc"),
                ],
                timeout=15.0,
            )
        except FetchError as exc:
            raise SourceError(f"互联网档案馆搜索失败：{exc}") from exc

        docs = [
            doc
            for doc in (dig(payload, "response", "docs", default=[]) or [])
            if doc.get("identifier")
        ][:8]
        if not docs:
            return []

        gate = asyncio.Semaphore(6)

        async def load(doc: dict[str, Any]) -> dict[str, Any] | None:
            async with gate:
                return await self._metadata(client, str(doc["identifier"]))

        metadata_list = await asyncio.gather(*(load(doc) for doc in docs), return_exceptions=True)

        per_item = max(1, math.ceil(limit / max(1, len(docs))))
        tracks: list[Track] = []
        for doc, meta in zip(docs, metadata_list):
            if len(tracks) >= limit:
                break
            if isinstance(meta, BaseException) or not meta:
                continue
            files = normalize_files(meta.get("files") or [])
            if not files:
                continue
            info = meta.get("metadata") or {}
            title = clean_text(info.get("title") or doc.get("title"), "未知曲目")
            tracks.extend(
                build_tracks(
                    identifier=str(doc["identifier"]),
                    title=title,
                    creator=_creator_text(info.get("creator") or doc.get("creator")),
                    files=files,
                    limit=min(per_item, limit - len(tracks)),
                )
            )
        return tracks

    async def _metadata(
        self, client: httpx.AsyncClient, identifier: str
    ) -> dict[str, Any] | None:
        cached = _cache.get(identifier)
        if cached and time.time() - cached[0] < _CACHE_TTL:
            return cached[1]
        try:
            payload = await fetch_json(
                client, "GET", _METADATA.format(identifier=identifier), timeout=15.0
            )
        except FetchError:
            return None
        if not isinstance(payload, dict) or not payload.get("files"):
            return None
        _cache[identifier] = (time.time(), payload)
        if len(_cache) > 400:
            cutoff = time.time() - _CACHE_TTL
            for key, item in list(_cache.items()):
                if item[0] < cutoff:
                    _cache.pop(key, None)
        return payload

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:
        identifier = str(track.extra.get("identifier") or "")
        name = str(track.extra.get("file") or "")
        if not identifier or not name:
            raise SourceError("互联网档案馆缺少文件信息")
        ext = normalize_ext(name.rsplit(".", 1)[-1]) if "." in name else "mp3"
        lossless = ext in LOSSLESS_EXTS
        quality = str(track.extra.get("quality") or ("flac" if lossless else "192k"))
        return AudioTarget(
            url=_DOWNLOAD.format(identifier=quote(identifier, safe=""), name=quote(name, safe="/")),
            ext=ext,
            bitrate=int(track.extra.get("bitrate") or (900 if lossless else 192)),
            quality=quality,
            size=int(track.extra.get("size") or 0),
            provider="Internet Archive · 公开文件",
        )
