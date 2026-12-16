"""跨音源取流 fallback。

某个音源拿不到可播放地址（会员曲、版权限制、接口失效）时，
自动去其他音源找同一首歌取流，而不是直接失败。
匹配必须严格：歌名一致、歌手对得上、时长接近，
伴奏/翻唱/片段/Remix 等异版一律不冒充原曲。
"""

from __future__ import annotations

import asyncio
import re

import httpx

from .models import AudioTarget, Track
from .sources import BY_KEY
from .sources.base import SourceError

# fallback 顺序：酷我公开直链成功率最高，其次网易云其他版本、酷狗、QQ。
_FALLBACK_KEYS = ["kuwo", "netease", "kugou", "qq"]

_BAD_MARKERS = (
    "伴奏", "翻唱", "翻自", "翻奏", "片段", "纯音乐", "钢琴", "karaoke",
    "instrumental", "cover", "remix", "dj", "live", "现场", "sped", "slowed",
    "升调", "降调", "ktv", "铃声", "剪辑", "串烧",
)


def _norm(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[\s\-_·・,，。!！?？'\"/\\|&+]+", "", text)
    return text


def _base_title(title: str) -> str:
    """去掉括号后缀得到歌名主体，如「成都 (Live)」→「成都」。"""
    stripped = re.sub(r"[（(\[【].*?[）)\]】]", "", title or "")
    return _norm(stripped) or _norm(title)


def _artist_match(track: Track, candidate: Track) -> bool:
    wanted = [_norm(a) for a in track.artists if _norm(a)]
    got = [_norm(a) for a in candidate.artists if _norm(a)]
    for w in wanted:
        for g in got:
            if w == g or (len(w) >= 2 and w in g) or (len(g) >= 2 and g in w):
                return True
    return False


def match_score(track: Track, candidate: Track) -> int:
    """<=0 表示不是同一首歌；分数越高越可信。"""
    if candidate.uid == track.uid:
        return 0
    title_raw = (candidate.title or "").lower()
    original_raw = (track.title or "").lower()
    for marker in _BAD_MARKERS:
        if marker in title_raw and marker not in original_raw:
            return 0
    base_wanted = _base_title(track.title)
    base_got = _base_title(candidate.title)
    if not base_wanted or not base_got:
        return 0
    if base_wanted == base_got:
        score = 100
    elif base_wanted in base_got or base_got in base_wanted:
        shorter = min(len(base_wanted), len(base_got))
        longer = max(len(base_wanted), len(base_got))
        if shorter / longer < 0.7:
            return 0
        score = 70
    else:
        return 0
    duration_diff = None
    if track.duration > 0 and candidate.duration > 0:
        duration_diff = abs(track.duration - candidate.duration)
        if duration_diff > 10:
            return 0
        score += max(0, 20 - duration_diff * 2)
    if _artist_match(track, candidate):
        score += 50
    elif duration_diff is None or duration_diff > 3 or score < 100:
        # 歌手对不上时，只有歌名完全一致且时长几乎相同才勉强接受
        return 0
    return score


async def _search_candidates(
    client: httpx.AsyncClient, track: Track
) -> list[tuple[int, Track]]:
    keyword = f"{track.title} {track.artists[0] if track.artists else ''}".strip()

    async def one(key: str) -> list[tuple[int, Track]]:
        source = BY_KEY.get(key)
        if source is None:
            return []
        try:
            results = await asyncio.wait_for(
                source.search(client, keyword, 10), timeout=12
            )
        except Exception:
            return []
        scored = []
        for candidate in results:
            score = match_score(track, candidate)
            if score > 0:
                scored.append((score, candidate))
        return scored

    groups = await asyncio.gather(*(one(key) for key in _FALLBACK_KEYS))
    candidates = [item for group in groups for item in group]
    best: dict[str, tuple[int, Track]] = {}
    for score, candidate in candidates:
        if candidate.uid not in best or score > best[candidate.uid][0]:
            best[candidate.uid] = (score, candidate)
    ranked = sorted(
        best.values(),
        key=lambda item: (
            -item[0],
            _FALLBACK_KEYS.index(item[1].source)
            if item[1].source in _FALLBACK_KEYS
            else 99,
        ),
    )
    return ranked[:6]


async def resolve_with_fallback(
    client: httpx.AsyncClient,
    track: Track,
    prefer_lossless: bool = False,
) -> AudioTarget:
    """先按原音源取流；失败则跨音源找同一首歌。

    全部失败时抛 SourceError，消息里列出已尝试的音源。
    """
    tried: list[str] = []
    primary = BY_KEY.get(track.source)
    primary_error: Exception | None = None
    if primary is not None:
        tried.append(primary.name)
        try:
            return await primary.resolve(
                client, track, prefer_lossless=prefer_lossless
            )
        except Exception as exc:  # noqa: BLE001 - 要继续 fallback
            primary_error = exc

    candidates = await _search_candidates(client, track)
    for _score, candidate in candidates:
        source = BY_KEY.get(candidate.source)
        if source is None:
            continue
        if source.name not in tried:
            tried.append(source.name)
        try:
            target = await asyncio.wait_for(
                source.resolve(client, candidate, prefer_lossless=prefer_lossless),
                timeout=15,
            )
        except Exception:  # noqa: BLE001 - 换下一个候选
            continue
        if target.provider:
            target.provider = f"{target.provider}（跨音源匹配）"
        else:
            target.provider = source.name
        return target

    tried_text = "、".join(tried) if tried else "无可用音源"
    detail = f"（{primary_error}）" if primary_error else ""
    raise SourceError(
        f"已尝试 {tried_text}，都取不到《{track.title}》的可播放地址{detail}，"
        "可能是会员/版权独占曲目"
    )
