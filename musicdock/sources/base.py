"""音源适配器的公共接口。"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx

from ..models import AudioTarget, LyricResult, Track

if TYPE_CHECKING:
    pass


class SourceError(RuntimeError):
    """音源级错误，消息会直接展示给用户。"""


class MusicSource:
    key: str = ""
    name: str = ""
    short: str = ""
    accent: str = "#c9a227"
    default_enabled: bool = True
    supports_lossless: bool = False
    note: str = ""
    homepage: str = ""

    async def search(
        self, client: httpx.AsyncClient, keyword: str, limit: int
    ) -> list[Track]:  # pragma: no cover - 接口声明
        raise NotImplementedError

    async def resolve(
        self, client: httpx.AsyncClient, track: Track, prefer_lossless: bool = True
    ) -> AudioTarget:  # pragma: no cover - 接口声明
        raise NotImplementedError

    async def lyrics(
        self, client: httpx.AsyncClient, track: Track
    ) -> LyricResult | None:
        return None

    def info(self) -> dict:
        return {
            "key": self.key,
            "name": self.name,
            "short": self.short,
            "accent": self.accent,
            "default_enabled": self.default_enabled,
            "supports_lossless": self.supports_lossless,
            "note": self.note,
            "homepage": self.homepage,
        }
