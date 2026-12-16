"""音质归一化。

不同音源报出来的格式五花八门（flac / FLAC / 无损 / 320kmp3 / 320000 / MP3H），
这里统一成四档：flac、320k、192k、128k、unknown。显示与排序都只认这几档。
"""

from __future__ import annotations

import re

LOSSLESS_EXTS = {"flac", "wav", "aiff", "aif", "ape", "alac", "dsf", "dff"}
MP3_EXTS = {"mp3", "m4a", "aac", "ogg", "oga", "opus", "wma"}

_RANK = {"flac": 4, "320k": 3, "192k": 2, "128k": 1, "unknown": 0}
_LABEL = {
    "flac": "无损",
    "320k": "320K",
    "192k": "192K",
    "128k": "128K",
    "unknown": "未知",
}


def quality_rank(quality: str) -> int:
    return _RANK.get(normalize_quality(quality), 0)


def quality_label(quality: str) -> str:
    return _LABEL.get(normalize_quality(quality), "未知")


def normalize_quality(value: str | int | float | None) -> str:
    """把各种写法的音质压成统一档位。"""
    if value is None:
        return "unknown"
    text = str(value).strip().lower()
    if not text:
        return "unknown"
    if text in LOSSLESS_EXTS or "flac" in text or "lossless" in text or "无损" in text:
        return "flac"
    if text in _RANK:
        return text

    # 先看明确写出的 320 / 192 / 128
    for kbps, name in ((320, "320k"), (192, "192k"), (128, "128k")):
        if re.search(rf"(?<!\d){kbps}(?!\d)", text):
            return name

    # 纯比特率数字，例如 320000、999000
    if text.isdigit():
        rate = int(text)
        if rate >= 900_000:  # 999k 这一档是各站的无损标记
            return "flac"
        if rate >= 256_000:
            return "320k"
        if rate >= 160_000:
            return "192k"
        if rate > 0:
            return "128k"
    return "unknown"


def normalize_ext(ext: str | None) -> str:
    text = (ext or "").strip().lower().lstrip(".")
    if text in {"jpeg", "jpg", "png", "webp", "gif"}:
        return text
    if text == "oga":
        return "ogg"
    if text == "m4a":
        return "m4a"
    return text or "mp3"


def ext_from_mime(mime: str | None, fallback: str = "mp3") -> str:
    text = (mime or "").lower()
    if "flac" in text:
        return "flac"
    if "wav" in text or "wave" in text:
        return "wav"
    if "aiff" in text:
        return "aiff"
    if "ogg" in text or "opus" in text:
        return "ogg"
    if "mp4" in text or "m4a" in text:
        return "m4a"
    if "mpeg" in text or "mp3" in text:
        return "mp3"
    return fallback


def quality_from(ext: str | None, bitrate_kbps: float | int | None = None) -> str:
    ext = normalize_ext(ext)
    if ext in LOSSLESS_EXTS:
        return "flac"
    if bitrate_kbps:
        rate = float(bitrate_kbps)
        if rate >= 256:
            return "320k"
        if rate >= 160:
            return "192k"
        if rate > 0:
            return "128k"
    return "unknown"


def is_audio_ext(ext: str | None) -> bool:
    return normalize_ext(ext) in LOSSLESS_EXTS | MP3_EXTS
