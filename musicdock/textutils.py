"""文本清洗与文件名处理。"""

from __future__ import annotations

import html
import re
import unicodedata
from pathlib import Path

from .config import MAX_FILENAME_BYTES

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_UNSAFE_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
# Windows 不允许把这些名字当文件名（大小写不敏感，带扩展名也不行）
_WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{index}" for index in range(1, 10)),
    *(f"lpt{index}" for index in range(1, 10)),
}
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\uFE0F]"
)


def strip_tags(text: str) -> str:
    return html.unescape(_TAG_RE.sub("", text or ""))


def clean_text(text: str | None, fallback: str = "") -> str:
    value = strip_tags(str(text or ""))
    value = unicodedata.normalize("NFKC", value)
    value = _WS_RE.sub(" ", value).strip()
    return value or fallback


def normalize_for_match(text: str) -> str:
    value = clean_text(text).lower()
    value = re.sub(r"[\s\-_·.,，。!！?？()（）\[\]【】'\"]+", "", value)
    return value


def sanitize_filename(name: str, max_bytes: int = MAX_FILENAME_BYTES) -> str:
    """生成跨平台安全的文件名，并按 UTF-8 字节数截断。"""
    value = unicodedata.normalize("NFKC", name or "")
    # 先把路径非法字符换成空格，避免 "<G>" 被误当成 HTML 标签整段删掉
    value = _UNSAFE_RE.sub(" ", value)
    value = _TAG_RE.sub("", value)
    value = _EMOJI_RE.sub("", value)
    value = _WS_RE.sub(" ", value).strip(" .")
    value = value or "未命名"
    if len(value.encode("utf-8")) > max_bytes:
        encoded = value.encode("utf-8")[:max_bytes]
        value = encoded.decode("utf-8", "ignore").rstrip(" .") or "未命名"
    if value.split(".", 1)[0].strip().lower() in _WINDOWS_RESERVED:
        value = f"_{value}"
    return value


def track_filename(artists: list[str], title: str, ext: str) -> str:
    artist_text = "、".join(a for a in artists if a) or "未知艺术家"
    stem = sanitize_filename(f"{artist_text} - {title}")
    return f"{stem}.{ext.lstrip('.')}"


def unique_path(directory: Path, filename: str) -> Path:
    """同名文件不覆盖，追加 (1)、(2)…"""
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for index in range(1, 1000):
        alt = directory / f"{stem} ({index}){suffix}"
        if not alt.exists():
            return alt
    raise FileExistsError(f"无法为 {filename} 找到可用文件名")


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds or 0))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{sec:02d}"
    return f"{minutes}:{sec:02d}"
