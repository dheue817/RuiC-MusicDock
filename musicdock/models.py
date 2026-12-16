"""领域模型：搜索结果、音频直链、下载任务。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .quality import normalize_quality, quality_label, quality_rank


@dataclass(slots=True)
class Track:
    """一个音源里的一首歌。uid 在进程内唯一标识它。"""

    source: str
    source_id: str
    title: str
    artists: list[str] = field(default_factory=list)
    album: str = ""
    duration: int = 0
    cover_url: str = ""
    qualities: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.title = (self.title or "未知曲目").strip()
        self.artists = [a.strip() for a in self.artists if a and a.strip()] or ["未知艺术家"]
        self.album = (self.album or "").strip()
        self.qualities = sorted(
            {normalize_quality(q) for q in self.qualities if q},
            key=quality_rank,
            reverse=True,
        )
        if not self.qualities:
            self.qualities = ["unknown"]

    @property
    def uid(self) -> str:
        return f"{self.source}:{self.source_id}"

    @property
    def artist_text(self) -> str:
        return " / ".join(self.artists)

    @property
    def lossless(self) -> bool:
        return "flac" in self.qualities

    @property
    def max_quality(self) -> str:
        return self.qualities[0]

    @property
    def max_quality_label(self) -> str:
        return quality_label(self.max_quality)

    def to_dict(self) -> dict[str, Any]:
        """给前端的公开字段。extra 留在服务端，不把各站内部参数发出去。"""
        return {
            "uid": self.uid,
            "source": self.source,
            "source_id": self.source_id,
            "title": self.title,
            "artists": self.artists,
            "artist_text": self.artist_text,
            "album": self.album,
            "duration": self.duration,
            "cover_url": self.cover_url,
            "qualities": self.qualities,
            "max_quality": self.max_quality,
            "max_quality_label": self.max_quality_label,
            "lossless": self.lossless,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Track":
        return cls(
            source=str(payload.get("source", "")),
            source_id=str(payload.get("source_id", "")),
            title=str(payload.get("title", "")),
            artists=list(payload.get("artists") or []),
            album=str(payload.get("album", "")),
            duration=int(payload.get("duration") or 0),
            cover_url=str(payload.get("cover_url", "")),
            qualities=list(payload.get("qualities") or []),
            extra=dict(payload.get("extra") or {}),
        )


@dataclass(slots=True)
class AudioTarget:
    """解析出来的一条可下载音频。"""

    url: str
    ext: str = "mp3"
    bitrate: int = 0
    quality: str = "unknown"
    size: int = 0
    provider: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def is_lossless(self) -> bool:
        return self.quality == "flac" or self.ext in {"flac", "wav", "aiff", "ape"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "ext": self.ext,
            "bitrate": self.bitrate,
            "quality": self.quality,
            "quality_label": quality_label(self.quality),
            "size": self.size,
            "provider": self.provider,
            "lossless": self.is_lossless,
        }


@dataclass(slots=True)
class LyricResult:
    lrc: str = ""
    translated: str = ""
    source: str = ""

    @property
    def has_content(self) -> bool:
        return bool(self.lrc.strip())
