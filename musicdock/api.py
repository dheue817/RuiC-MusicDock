"""FastAPI 应用：搜索、歌词、下载队列、曲库与设置。"""

from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .config import APP_CN, APP_NAME, MUSIC_DIR, ensure_dirs
from .cover import cover_extension, cover_mime, fetch_image
from .download import DownloadManager
from .http import make_client
from .library import Library
from .lyrics import LyricsService
from .models import Track
from .platform_utils import open_folder, reveal_path
from .playlist import fetch_playlist
from .resolve import resolve_with_fallback
from .search import SearchService
from .tagging import read_cover, read_lyrics
from .textutils import sanitize_filename
import httpx

from .sources import BY_KEY, get_source, source_infos
from .sources import mirrors
from .sources.base import SourceError

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
_AUDIO_TYPES = {
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "ogg": "audio/ogg",
    "wav": "audio/wav",
    "aiff": "audio/aiff",
}


class DownloadRequest(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    quality: str = "lossless"


class PlaylistRequest(BaseModel):
    url: str


class FavoriteRequest(BaseModel):
    uid: str | None = None
    track: dict[str, Any] | None = None


class PlaylistCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    cover_url: str = ""
    items: list[dict[str, Any]] = Field(default_factory=list)


class PlaylistUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    cover_url: str | None = None


class PlaylistTracksRequest(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)


class SettingsUpdate(BaseModel):
    save_dir: str | None = None
    concurrency: int | None = Field(default=None, ge=1, le=4)
    mirror_enabled: bool | None = None
    quality_pref: str | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_dirs()
    library = Library()
    settings = library.settings()
    mirrors.set_enabled(settings.get("mirror_enabled", "1") == "1")
    search = SearchService()
    lyrics = LyricsService()
    manager = DownloadManager(
        library=library,
        search=search,
        lyrics=lyrics,
        concurrency=int(settings.get("concurrency", "2") or 2),
    )
    await manager.start()
    app.state.library = library
    app.state.search = search
    app.state.lyrics = lyrics
    app.state.manager = manager
    app.state.started_at = time.time()
    try:
        yield
    finally:
        await manager.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="MusicDock API",
        description="本地优先的多音源音乐搜索与下载工作台",
        version=__version__,
        lifespan=lifespan,
    )
    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        target = WEB_DIR / "index.html"
        if not target.exists():
            raise HTTPException(status_code=404, detail="前端文件缺失")
        return FileResponse(target)

    @app.get("/api/health")
    async def health(request: Request):
        manager: DownloadManager = request.app.state.manager
        library: Library = request.app.state.library
        return {
            "app": APP_NAME,
            "app_cn": APP_CN,
            "version": __version__,
            "uptime": int(time.time() - request.app.state.started_at),
            "sources": len(BY_KEY),
            "active_jobs": len(manager.snapshot()["active"]),
            "library": library.stats(),
            "music_dir": str(manager.library.settings().get("save_dir", MUSIC_DIR)),
            "mirror_enabled": mirrors.mirror_available(),
        }

    @app.get("/api/sources")
    async def sources():
        return {"sources": source_infos()}

    @app.get("/api/search")
    async def search(
        request: Request,
        q: str = Query(..., min_length=1, max_length=100),
        sources: str = "",
        limit: int = Query(12, ge=1, le=30),
    ):
        keys = [key.strip() for key in sources.split(",") if key.strip()] or None
        search_service: SearchService = request.app.state.search
        async with make_client() as client:
            return await search_service.search_all(client, q.strip(), keys, limit)

    @app.get("/api/search/stream")
    async def search_stream(
        request: Request,
        q: str = Query(..., min_length=1, max_length=100),
        sources: str = "",
        limit: int = Query(12, ge=1, le=30),
    ):
        keys = [key.strip() for key in sources.split(",") if key.strip()] or None
        search_service: SearchService = request.app.state.search

        async def event_generator():
            async with make_client() as client:
                try:
                    async for event in search_service.stream(client, q.strip(), keys, limit):
                        if await request.is_disconnected():
                            break
                        yield _sse(event)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    yield _sse({"type": "error", "message": f"搜索中断：{exc}"})

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/track/{uid:path}")
    async def track_detail(request: Request, uid: str):
        track = _require_track(request, uid)
        return {"track": track.to_dict()}

    @app.get("/api/lyrics/{uid:path}")
    async def lyrics(request: Request, uid: str):
        track = _require_track(request, uid)
        service: LyricsService = request.app.state.lyrics
        async with make_client() as client:
            payload = await service.get(client, track)
        return {"track": track.to_dict(), "lyrics": payload}

    @app.get("/api/preview/{uid:path}")
    async def preview(request: Request, uid: str):
        """试听代理：替浏览器补上 Referer/Range，避免第三方直链防盗链。"""
        track = _require_track(request, uid)
        client = make_client()
        upstream = None
        try:
            target = await asyncio.wait_for(
                resolve_with_fallback(client, track, prefer_lossless=False),
                timeout=60,
            )
            headers = dict(target.headers or {})
            range_header = request.headers.get("range")
            if range_header:
                headers["Range"] = range_header
            upstream_request = client.build_request(
                "GET",
                target.url,
                headers=headers,
                timeout=httpx.Timeout(60.0, connect=15.0, read=60.0),
            )
            upstream = await client.send(upstream_request, stream=True)
            if upstream.status_code >= 400:
                raise HTTPException(
                    status_code=502,
                    detail=f"试听源返回 HTTP {upstream.status_code}",
                )
            passthrough = {}
            for key in ("content-type", "content-length", "content-range", "accept-ranges", "cache-control"):
                value = upstream.headers.get(key)
                if value:
                    passthrough[key] = value

            async def body():
                try:
                    async for chunk in upstream.aiter_raw():
                        yield chunk
                finally:
                    await upstream.aclose()
                    await client.aclose()

            return StreamingResponse(
                body(), status_code=upstream.status_code, headers=passthrough
            )
        except HTTPException:
            if upstream is not None:
                await upstream.aclose()
            await client.aclose()
            raise
        except Exception as exc:
            if upstream is not None:
                await upstream.aclose()
            await client.aclose()
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/downloads")
    async def enqueue_downloads(request: Request, payload: DownloadRequest):
        if not payload.items:
            raise HTTPException(status_code=400, detail="没有选择歌曲")
        if len(payload.items) > 100:
            raise HTTPException(status_code=400, detail="一次最多 100 首")
        search_service: SearchService = request.app.state.search
        library: Library = request.app.state.library
        manager: DownloadManager = request.app.state.manager
        tracks: list[Track] = []
        for item in payload.items:
            track = _resolve_item(search_service, item, library)
            if track and track.source in BY_KEY:
                tracks.append(track)
        if not tracks:
            raise HTTPException(status_code=404, detail="搜索结果已过期，请重新搜索")
        jobs = manager.enqueue(tracks, payload.quality)
        return {"jobs": jobs, "count": len(jobs)}

    @app.get("/api/downloads")
    async def download_snapshot(request: Request):
        manager: DownloadManager = request.app.state.manager
        return manager.snapshot()

    @app.delete("/api/downloads/{job_id}")
    async def cancel_download(request: Request, job_id: str):
        manager: DownloadManager = request.app.state.manager
        if not manager.cancel(job_id):
            raise HTTPException(status_code=404, detail="任务不存在或已结束")
        return {"canceled": job_id}

    @app.get("/api/events")
    async def events(request: Request):
        manager: DownloadManager = request.app.state.manager

        async def generator():
            queue = manager.subscribe()
            try:
                yield _sse({"type": "snapshot", "data": manager.snapshot()})
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    yield _sse(event)
            finally:
                manager.unsubscribe(queue)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/library")
    async def library_list(
        request: Request,
        q: str = "",
        limit: int = Query(200, ge=1, le=1000),
    ):
        library: Library = request.app.state.library
        return {
            "items": library.list(limit=limit, query=q.strip()),
            "stats": library.stats(),
        }

    @app.delete("/api/library/{item_id}")
    async def library_delete(request: Request, item_id: int, delete_file: bool = True):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        if delete_file:
            path = Path(item["path"])
            suffix = path.suffix.lower().lstrip(".")
            if path.is_file() and suffix in _AUDIO_TYPES:
                path.unlink(missing_ok=True)
                path.with_suffix(".lrc").unlink(missing_ok=True)
        library.delete(item_id)
        return {"deleted": item_id}

    @app.get("/api/library/{item_id}/stream")
    async def library_stream(request: Request, item_id: int):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        path = Path(item["path"])
        if not path.is_file():
            raise HTTPException(status_code=404, detail="音频文件已被移动或删除")
        return _stream_file(path, request)

    @app.get("/api/library/{item_id}/lyrics")
    async def library_lyrics(request: Request, item_id: int):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        path = Path(item["path"])
        lrc = ""
        source = ""
        if path.is_file():
            lrc_path = path.with_suffix(".lrc")
            if lrc_path.is_file():
                try:
                    lrc = lrc_path.read_text(encoding="utf-8")
                    source = "本地文件"
                except OSError:
                    lrc = ""
            if not lrc.strip():
                lrc = read_lyrics(path)
                source = "内嵌标签" if lrc else ""
        if not lrc.strip():
            # 下载时没配到歌词的，播放时再按标题 + 歌手在线找一次
            track = Track(
                source=str(item["source"]),
                source_id=str(item["source_id"]),
                title=str(item["title"]),
                artists=list(item["artists"]),
                album=str(item.get("album") or ""),
                duration=int(item.get("duration") or 0),
                cover_url=str(item.get("cover_url") or ""),
            )
            try:
                service: LyricsService = request.app.state.lyrics
                async with make_client() as client:
                    payload = await asyncio.wait_for(
                        service.get(client, track), timeout=15
                    )
                lrc = str(payload.get("lrc") or "")
                source = str(payload.get("source") or "") if lrc else ""
            except Exception:
                lrc = ""
        return {"lrc": lrc, "source": source, "matched": False}

    @app.get("/api/library/{item_id}/cover")
    async def library_cover(request: Request, item_id: int):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        path = Path(item["path"])
        data = read_cover(path) if path.is_file() else b""
        if not data and item.get("cover_url"):
            async with make_client() as client:
                data = await fetch_image(client, str(item["cover_url"]))
        if not data:
            raise HTTPException(status_code=404, detail="这首没有可用封面")
        ext = cover_extension(data) or "jpg"
        filename = sanitize_filename(f"{item['artist_text']} - {item['title']}") + f".{ext}"
        quoted = quote(filename)
        return Response(
            content=data,
            media_type=cover_mime(ext),
            headers={
                "Content-Disposition": (
                    f'attachment; filename="cover.{ext}"; filename*=UTF-8\'\'{quoted}'
                )
            },
        )

    @app.post("/api/library/{item_id}/reveal")
    async def reveal_in_folder(request: Request, item_id: int):
        library: Library = request.app.state.library
        item = library.get(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        path = Path(item["path"])
        if not path.exists():
            raise HTTPException(status_code=404, detail="文件不存在")
        try:
            reveal_path(path)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"无法打开文件夹：{exc}") from exc
        return {"ok": True}

    @app.post("/api/open-folder")
    async def open_music_folder(request: Request):
        library: Library = request.app.state.library
        folder = Path(library.settings().get("save_dir", MUSIC_DIR)).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        try:
            open_folder(folder)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"无法打开文件夹：{exc}") from exc
        return {"ok": True, "path": str(folder)}

    @app.post("/api/playlist")
    async def playlist(request: Request, payload: PlaylistRequest):
        search_service: SearchService = request.app.state.search
        async with make_client() as client:
            try:
                result = await fetch_playlist(client, payload.url.strip())
            except SourceError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        tracks = result.pop("_tracks", [])
        search_service.remember(tracks)
        return result

    # ---------- 我的收藏 ----------

    @app.get("/api/favorites")
    async def list_favorites(
        request: Request,
        q: str = "",
        limit: int = Query(500, ge=1, le=2000),
    ):
        library: Library = request.app.state.library
        items = library.list_favorites(query=q.strip(), limit=limit)
        return {
            "items": items,
            "uids": library.favorite_uids(),
            "count": len(items),
        }

    @app.post("/api/favorites")
    async def add_favorite(request: Request, payload: FavoriteRequest):
        search_service: SearchService = request.app.state.search
        library: Library = request.app.state.library
        item_dict = dict(payload.track or {})
        if payload.uid and not item_dict.get("uid"):
            item_dict["uid"] = payload.uid
        track = _resolve_item(search_service, item_dict, library)
        if not track or not track.source or not track.source_id:
            raise HTTPException(status_code=400, detail="无效的曲目信息")
        search_service.remember([track])
        saved = library.add_favorite(track)
        return {"favorite": saved, "uid": track.uid}

    @app.delete("/api/favorites/{uid:path}")
    async def remove_favorite(request: Request, uid: str):
        library: Library = request.app.state.library
        if not library.remove_favorite(uid):
            raise HTTPException(status_code=404, detail="该曲目不在收藏中")
        return {"removed": uid}

    # ---------- 播放列表（本地歌单） ----------

    @app.get("/api/playlists")
    async def list_playlists(request: Request):
        library: Library = request.app.state.library
        playlists = library.list_playlists()
        return {"playlists": playlists, "count": len(playlists)}

    @app.post("/api/playlists")
    async def create_playlist(request: Request, payload: PlaylistCreateRequest):
        library: Library = request.app.state.library
        search_service: SearchService = request.app.state.search
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="播放列表名称不能为空")
        created = library.create_playlist(
            name=name,
            description=payload.description.strip(),
            cover_url=payload.cover_url.strip(),
        )
        if payload.items:
            tracks: list[Track] = []
            for item in payload.items[:500]:
                track = _resolve_item(search_service, item, library)
                if track and track.source and track.source_id:
                    tracks.append(track)
            if tracks:
                search_service.remember(tracks)
                updated = library.add_tracks_to_playlist(int(created["id"]), tracks)
                if updated:
                    created = updated
        return {"playlist": created}

    @app.get("/api/playlists/{playlist_id}")
    async def get_playlist_detail(request: Request, playlist_id: int):
        library: Library = request.app.state.library
        detail = library.get_playlist(playlist_id, include_tracks=True)
        if not detail:
            raise HTTPException(status_code=404, detail="播放列表不存在")
        return {"playlist": detail}

    @app.put("/api/playlists/{playlist_id}")
    async def update_playlist_meta(
        request: Request, playlist_id: int, payload: PlaylistUpdateRequest
    ):
        library: Library = request.app.state.library
        if payload.name is not None and not payload.name.strip():
            raise HTTPException(status_code=400, detail="播放列表名称不能为空")
        updated = library.update_playlist(
            playlist_id,
            name=payload.name,
            description=payload.description,
            cover_url=payload.cover_url,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="播放列表不存在")
        return {"playlist": updated}

    @app.delete("/api/playlists/{playlist_id}")
    async def delete_playlist(request: Request, playlist_id: int):
        library: Library = request.app.state.library
        if not library.delete_playlist(playlist_id):
            raise HTTPException(status_code=404, detail="播放列表不存在")
        return {"deleted": playlist_id}

    @app.post("/api/playlists/{playlist_id}/tracks")
    async def add_playlist_tracks(
        request: Request, playlist_id: int, payload: PlaylistTracksRequest
    ):
        if not payload.items:
            raise HTTPException(status_code=400, detail="没有选择歌曲")
        library: Library = request.app.state.library
        search_service: SearchService = request.app.state.search
        tracks: list[Track] = []
        for item in payload.items[:500]:
            track = _resolve_item(search_service, item, library)
            if track and track.source and track.source_id:
                tracks.append(track)
        if not tracks:
            raise HTTPException(status_code=400, detail="没有可添加的有效曲目")
        search_service.remember(tracks)
        updated = library.add_tracks_to_playlist(playlist_id, tracks)
        if not updated:
            raise HTTPException(status_code=404, detail="播放列表不存在")
        return {"playlist": updated, "added": updated.get("added_count", 0)}

    @app.delete("/api/playlists/{playlist_id}/tracks/{uid:path}")
    async def remove_playlist_track(request: Request, playlist_id: int, uid: str):
        library: Library = request.app.state.library
        if not library.remove_track_from_playlist(playlist_id, uid):
            raise HTTPException(status_code=404, detail="曲目不在该播放列表中")
        return {"removed": uid, "playlist_id": playlist_id}

    @app.get("/api/settings")
    async def get_settings(request: Request):
        library: Library = request.app.state.library
        values = library.settings()
        return {
            "save_dir": values.get("save_dir", str(MUSIC_DIR)),
            "concurrency": int(values.get("concurrency", "2") or 2),
            "mirror_enabled": mirrors.mirror_available(),
            "quality_pref": values.get("quality_pref", "lossless"),
            "music_dir": str(MUSIC_DIR),
            "version": __version__,
        }

    @app.put("/api/settings")
    async def update_settings(request: Request, payload: SettingsUpdate):
        library: Library = request.app.state.library
        updates: dict[str, str] = {}
        if payload.save_dir is not None:
            folder = Path(payload.save_dir).expanduser()
            if not folder.is_absolute():
                raise HTTPException(status_code=400, detail="请填写绝对路径")
            try:
                folder.mkdir(parents=True, exist_ok=True)
                probe = folder / ".musicdock-write-test"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink(missing_ok=True)
            except OSError as exc:
                raise HTTPException(status_code=400, detail=f"目录不可写：{exc}") from exc
            updates["save_dir"] = str(folder)
        if payload.concurrency is not None:
            updates["concurrency"] = str(payload.concurrency)
        if payload.mirror_enabled is not None:
            mirrors.set_enabled(payload.mirror_enabled)
            updates["mirror_enabled"] = "1" if payload.mirror_enabled else "0"
        if payload.quality_pref is not None:
            if payload.quality_pref not in {"lossless", "best", "standard"}:
                raise HTTPException(status_code=400, detail="未知的音质偏好")
            updates["quality_pref"] = payload.quality_pref
        library.save_settings(updates)
        values = library.settings()
        return {
            "save_dir": values.get("save_dir"),
            "concurrency": int(values.get("concurrency", "2") or 2),
            "mirror_enabled": mirrors.mirror_available(),
            "quality_pref": values.get("quality_pref", "lossless"),
            "restart_required": payload.concurrency is not None,
        }

    return app


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _require_track(request: Request, uid: str) -> Track:
    search_service: SearchService = request.app.state.search
    track = search_service.get(uid)
    if not track:
        library: Library = request.app.state.library
        track = library.find_track(uid)
        if track:
            search_service.remember([track])
    if not track:
        raise HTTPException(status_code=404, detail="结果已过期，请重新搜索")
    return track


def _resolve_item(
    search_service: SearchService,
    item: dict[str, Any],
    library: Library | None = None,
) -> Track | None:
    uid = str(item.get("uid") or "")
    if uid:
        cached = search_service.get(uid)
        if cached:
            return cached
    if item.get("source") and item.get("source_id"):
        track = Track.from_dict(item)
        if not track.extra and library is not None:
            stored = library.find_track(track.uid)
            if stored and stored.extra:
                track.extra = stored.extra
        return track
    if uid and library is not None:
        stored = library.find_track(uid)
        if stored:
            return stored
    return None


def _stream_file(path: Path, request: Request) -> StreamingResponse | FileResponse:
    size = path.stat().st_size
    media_type = _AUDIO_TYPES.get(path.suffix.lower().lstrip("."), "application/octet-stream")
    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(
            path,
            media_type=media_type,
            headers={"Accept-Ranges": "bytes", "Content-Length": str(size)},
        )
    parsed = _parse_range(range_header, size)
    if not parsed:
        return StreamingResponse(
            iter(()),
            status_code=416,
            headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
        )
    start, end = parsed
    length = end - start + 1
    return StreamingResponse(
        _iter_file(path, start, end),
        status_code=206,
        media_type=media_type,
        headers={
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
        },
    )


def _parse_range(header: str, size: int) -> tuple[int, int] | None:
    match = re.match(r"bytes=(\d*)-(\d*)", header.strip())
    if not match:
        return None
    start_text, end_text = match.groups()
    if start_text == "" and end_text == "":
        return None
    if start_text == "":
        suffix = int(end_text)
        if suffix <= 0:
            return None
        start = max(0, size - suffix)
        end = size - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
    if start >= size or start > end:
        return None
    return start, min(end, size - 1)


def _iter_file(path: Path, start: int, end: int):
    remaining = end - start + 1
    with path.open("rb") as handle:
        handle.seek(start)
        while remaining > 0:
            chunk = handle.read(min(256 * 1024, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


app = create_app()
