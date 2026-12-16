"""音源注册表。"""

from __future__ import annotations

from .audius import AudiusSource
from .base import MusicSource, SourceError
from .ccmixter import CCMixterSource
from .fivesing import FiveSingSource
from .fma import FreeMusicArchiveSource
from .internetarchive import InternetArchiveSource
from .jamendo import JamendoSource
from .kugou import KugouSource
from .kuwo import KuwoSource
from .netease import NeteaseSource
from .qq import QQSource
from .wikimedia import WikimediaSource

ALL_SOURCES: list[MusicSource] = [
    NeteaseSource(),
    KuwoSource(),
    FiveSingSource(),
    AudiusSource(),
    CCMixterSource(),
    WikimediaSource(),
    JamendoSource(),
    FreeMusicArchiveSource(),
    QQSource(),
    KugouSource(),
    InternetArchiveSource(),
]

BY_KEY: dict[str, MusicSource] = {source.key: source for source in ALL_SOURCES}
DEFAULT_KEYS: list[str] = [source.key for source in ALL_SOURCES if source.default_enabled]


def get_source(key: str) -> MusicSource:
    source = BY_KEY.get(key)
    if not source:
        raise SourceError(f"未知音源：{key}")
    return source


def source_infos() -> list[dict]:
    return [source.info() for source in ALL_SOURCES]
