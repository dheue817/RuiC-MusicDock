"""歌单解析：网易云 / 酷我 / QQ 音乐的公开歌单链接。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from .http import FetchError, dig, fetch, fetch_json, parse_json
from .models import Track
from .quality import normalize_ext
from .sources.base import SourceError


class PlaylistResult(dict):
    pass


def detect_playlist(url: str) -> tuple[str, str] | None:
    """返回 (音源, 歌单 id)，识别不了返回 None。"""
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    query = parse_qs(parsed.query)
    if "music.163.com" in host:
        playlist_id = (query.get("id") or [""])[0]
        if not playlist_id and parsed.fragment:
            frag_query = parse_qs(parsed.fragment.split("?", 1)[1]) if "?" in parsed.fragment else {}
            playlist_id = (frag_query.get("id") or [""])[0]
        if not playlist_id:
            match = re.search(r"/playlist/(\d+)", parsed.fragment or parsed.path)
            playlist_id = match.group(1) if match else ""
        if playlist_id.isdigit():
            return "netease", playlist_id
    if "kuwo.cn" in host:
        match = re.search(r"/playlist_detail/(\d+)", parsed.path)
        playlist_id = match.group(1) if match else (query.get("pid") or [""])[0]
        if playlist_id.isdigit():
            return "kuwo", playlist_id
    if "y.qq.com" in host:
        match = re.search(r"/playlist/(\d+)", parsed.path)
        playlist_id = match.group(1) if match else (query.get("disstid") or [""])[0]
        if playlist_id.isdigit():
            return "qq", playlist_id
    return None


async def fetch_playlist(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    detected = detect_playlist(url)
    if not detected:
        raise SourceError("只支持网易云、酷我、QQ 音乐的公开歌单链接")
    source, playlist_id = detected
    if source == "netease":
        return await _netease_playlist(client, playlist_id)
    if source == "kuwo":
        return await _kuwo_playlist(client, playlist_id)
    return await _qq_playlist(client, playlist_id)


async def _netease_playlist(client: httpx.AsyncClient, playlist_id: str) -> dict[str, Any]:
    try:
        payload = await fetch_json(
            client,
            "GET",
            "https://music.163.com/api/v6/playlist/detail",
            params={"id": playlist_id, "n": "1000", "s": "0"},
            headers={"Referer": "https://music.163.com/"},
            timeout=12.0,
        )
    except FetchError as exc:
        raise SourceError(f"网易云歌单解析失败：{exc}") from exc
    playlist = dig(payload, "playlist", default={}) or {}
    track_ids = [str(item.get("id")) for item in (playlist.get("trackIds") or []) if item.get("id")]
    track_ids = track_ids[:300]
    songs: list[dict] = []
    if track_ids:
        try:
            detail = await fetch_json(
                client,
                "POST",
                "https://music.163.com/api/song/detail",
                data={"ids": "[" + ",".join(track_ids) + "]"},
                headers={"Referer": "https://music.163.com/"},
                timeout=12.0,
            )
            songs = detail.get("songs") or []
        except FetchError:
            songs = playlist.get("tracks") or []
    else:
        songs = playlist.get("tracks") or []

    by_id = {str(song.get("id")): song for song in songs if isinstance(song, dict)}
    tracks: list[Track] = []
    for song_id in track_ids or list(by_id):
        song = by_id.get(str(song_id))
        if not song:
            continue
        # /api/song/detail 用 artists/album/duration，新接口用 ar/al/dt
        album = song.get("al") or song.get("album") or {}
        artists_raw = song.get("ar") or song.get("artists") or []
        maxbr = int(dig(song, "privilege", "maxbr", default=0) or 0)
        if maxbr >= 999000 or song.get("sqMusic"):
            qualities = ["flac", "320k", "128k"]
        elif maxbr >= 320000 or song.get("hMusic"):
            qualities = ["320k", "128k"]
        else:
            qualities = ["128k"]
        cover = str(album.get("picUrl") or "")
        if cover and "?" not in cover:
            cover += "?param=240y240"
        duration_ms = int(song.get("dt") or song.get("duration") or 0)
        tracks.append(
            Track(
                source="netease",
                source_id=str(song_id),
                title=str(song.get("name") or "未知曲目"),
                artists=[
                    str(a.get("name"))
                    for a in artists_raw
                    if isinstance(a, dict) and a.get("name")
                ],
                album=str(album.get("name") or ""),
                duration=int(duration_ms / 1000),
                cover_url=cover,
                qualities=qualities,
                extra={"fee": song.get("fee")},
            )
        )
    return {
        "source": "netease",
        "id": playlist_id,
        "title": str(playlist.get("name") or "网易云歌单"),
        "cover": str(playlist.get("coverImgUrl") or ""),
        "count": len(tracks),
        "tracks": [track.to_dict() for track in tracks],
        "_tracks": tracks,
    }


async def _kuwo_playlist(client: httpx.AsyncClient, playlist_id: str) -> dict[str, Any]:
    try:
        response = await fetch(
            client,
            "GET",
            "https://m.kuwo.cn/newh5app/wapi/api/www/playlist/playListInfo",
            params={"pid": playlist_id, "pn": "1", "rn": "300"},
            timeout=12.0,
        )
        payload = parse_json(response.text)
    except (FetchError, ValueError) as exc:
        raise SourceError(f"酷我歌单解析失败：{exc}") from exc
    data = payload.get("data") or {}
    items = data.get("musicList") or data.get("list") or []
    tracks: list[Track] = []
    for item in items:
        rid = str(item.get("rid") or item.get("musicrid") or "").replace("MUSIC_", "")
        if not rid:
            continue
        pic = str(item.get("pic") or item.get("albumpic") or "")
        if pic and not pic.startswith("http"):
            pic = "https://img1.kuwo.cn/star/albumcover/" + pic.lstrip("/")
        tracks.append(
            Track(
                source="kuwo",
                source_id=rid,
                title=str(item.get("name") or "未知曲目"),
                artists=[str(item.get("artist") or "未知艺术家")],
                album=str(item.get("album") or ""),
                duration=int(item.get("duration") or 0),
                cover_url=pic,
                qualities=["320k", "128k"],
                extra={"rid": rid},
            )
        )
    return {
        "source": "kuwo",
        "id": playlist_id,
        "title": str(data.get("title") or data.get("name") or "酷我歌单"),
        "cover": str(data.get("img") or data.get("img700") or ""),
        "count": len(tracks),
        "tracks": [track.to_dict() for track in tracks],
        "_tracks": tracks,
    }


async def _qq_playlist(client: httpx.AsyncClient, playlist_id: str) -> dict[str, Any]:
    try:
        payload = await fetch_json(
            client,
            "GET",
            "https://c.y.qq.com/qzone/fcg-bin/fcg_ucc_getcdinfo_byids_cp.fcg",
            params={
                "type": "1",
                "json": "1",
                "utf8": "1",
                "onlysong": "0",
                "disstid": playlist_id,
                "format": "json",
            },
            headers={"Referer": "https://y.qq.com/"},
            timeout=12.0,
        )
    except FetchError as exc:
        raise SourceError(f"QQ 音乐歌单解析失败：{exc}") from exc
    cdlist = payload.get("cdlist") or []
    playlist = cdlist[0] if cdlist else {}
    songs = playlist.get("songlist") or []
    tracks: list[Track] = []
    for song in songs:
        mid = str(song.get("songmid") or "")
        if not mid:
            continue
        album_mid = str(song.get("albummid") or "")
        tracks.append(
            Track(
                source="qq",
                source_id=mid,
                title=str(song.get("songname") or song.get("name") or "未知曲目"),
                artists=[
                    str(s.get("name"))
                    for s in (song.get("singer") or [])
                    if isinstance(s, dict) and s.get("name")
                ],
                album=str(song.get("albumname") or ""),
                duration=int(song.get("interval") or 0),
                cover_url=(
                    f"https://y.gtimg.cn/music/photo_new/T002R300x300M000{album_mid}.jpg"
                    if album_mid
                    else ""
                ),
                qualities=["320k", "128k"],
                extra={"mid": mid},
            )
        )
    return {
        "source": "qq",
        "id": playlist_id,
        "title": str(playlist.get("dissname") or "QQ 音乐歌单"),
        "cover": str(playlist.get("logo") or ""),
        "count": len(tracks),
        "tracks": [track.to_dict() for track in tracks],
        "_tracks": tracks,
    }
