"""下载队列：解析直链 → 流式下载 → 打标/歌词 → 写入曲库。

同一个进程里最多跑 N 个任务（默认 2），所有进度通过内存事件推给前端 SSE。
下载先写 `.part`，完整校验后才改名，避免半截文件混进曲库。
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .config import DOWNLOAD_CHUNK, MUSIC_DIR, ensure_dirs
from .cover import resolve_cover, save_cover
from .http import FetchError, make_client, sniff_ext
from .library import Library
from .lyrics import LyricsService
from .models import AudioTarget, Track
from .quality import quality_label
from .resolve import resolve_with_fallback
from .search import SearchService
from .sources import get_source
from .tagging import embed_metadata, read_duration, save_lrc
from .textutils import track_filename, unique_path

class DownloadCancelled(Exception):
    """用户在下载过程中取消任务。"""


_ACTIVE_STATES = {"queued", "resolving", "downloading", "tagging"}
_STATUS_TEXT = {
    "queued": "排队中",
    "resolving": "解析地址",
    "downloading": "下载中",
    "tagging": "写入标签",
    "done": "已完成",
    "failed": "失败",
    "canceled": "已取消",
}


def _suspicious_payload(content_type: str, head: bytes) -> bool:
    """判断拿到的是不是错误页。

    Jamendo 这类站点会用 text/html 声明真正的音频文件，所以先看文件头：
    只要能认出音频容器就放行，认不出才结合 Content-Type 判错。
    """
    if sniff_ext(head):
        return False
    if content_type.startswith(("text/html", "application/json")):
        return True
    return head.lstrip().startswith((b"<", b"{", b"["))


@dataclass
class DownloadJob:
    track: Track
    quality_pref: str = "lossless"
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: str = "queued"
    bytes_done: int = 0
    bytes_total: int = 0
    speed: float = 0.0
    quality: str = ""
    ext: str = ""
    path: str = ""
    provider: str = ""
    note: str = ""
    error: str = ""
    created_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    finished_at: float = 0.0
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    @property
    def active(self) -> bool:
        return self.status in _ACTIVE_STATES

    def to_dict(self) -> dict[str, Any]:
        percent = (
            round(self.bytes_done / self.bytes_total * 100, 1)
            if self.bytes_total
            else 0
        )
        return {
            "id": self.id,
            "track": self.track.to_dict(),
            "quality_pref": self.quality_pref,
            "status": self.status,
            "status_text": _STATUS_TEXT.get(self.status, self.status),
            "percent": min(100.0, percent),
            "bytes_done": self.bytes_done,
            "bytes_total": self.bytes_total,
            "speed": round(self.speed, 1),
            "quality": self.quality,
            "quality_label": quality_label(self.quality) if self.quality else "",
            "ext": self.ext,
            "path": self.path,
            "provider": self.provider,
            "note": self.note,
            "error": self.error,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
        }


class DownloadManager:
    def __init__(
        self,
        library: Library,
        search: SearchService,
        lyrics: LyricsService,
        concurrency: int = 2,
    ) -> None:
        self.library = library
        self.search = search
        self.lyrics = lyrics
        self.concurrency = max(1, min(concurrency, 4))
        self.jobs: dict[str, DownloadJob] = {}
        self.queue: asyncio.Queue[DownloadJob] = asyncio.Queue()
        self.subscribers: set[asyncio.Queue[dict]] = set()
        self._workers: list[asyncio.Task] = []
        self._client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        self._client = make_client()
        for index in range(self.concurrency):
            self._workers.append(asyncio.create_task(self._worker(index)))

    async def stop(self) -> None:
        for worker in self._workers:
            worker.cancel()
        self._workers.clear()
        if self._client:
            await self._client.aclose()
            self._client = None

    # ---------- 对外接口 ----------

    def enqueue(self, tracks: Iterable[Track], quality_pref: str = "lossless") -> list[dict]:
        quality_pref = quality_pref if quality_pref in {"lossless", "best", "standard"} else "lossless"
        created: list[DownloadJob] = []
        for track in tracks:
            existing = next(
                (job for job in self.jobs.values() if job.track.uid == track.uid and job.active),
                None,
            )
            if existing:
                created.append(existing)
                continue
            job = DownloadJob(track=track, quality_pref=quality_pref)
            self.jobs[job.id] = job
            self.queue.put_nowait(job)
            created.append(job)
            self._emit({"type": "job", "job": job.to_dict()})
        return [job.to_dict() for job in created]

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or not job.active:
            return False
        job.cancel_event.set()
        if job.status == "queued":
            job.status = "canceled"
            job.finished_at = time.time()
            self._emit({"type": "job", "job": job.to_dict()})
        return True

    def snapshot(self) -> dict[str, Any]:
        jobs = sorted(self.jobs.values(), key=lambda job: job.created_at, reverse=True)
        active = [job.to_dict() for job in jobs if job.active]
        recent = [job.to_dict() for job in jobs if not job.active][:30]
        return {"active": active, "recent": recent, "concurrency": self.concurrency}

    def subscribe(self) -> asyncio.Queue[dict]:
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=200)
        self.subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict]) -> None:
        self.subscribers.discard(queue)

    def _emit(self, event: dict) -> None:
        for queue in list(self.subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                self.subscribers.discard(queue)

    # ---------- 队列执行 ----------

    async def _worker(self, index: int) -> None:
        while True:
            job = await self.queue.get()
            try:
                if job.cancel_event.is_set():
                    job.status = "canceled"
                    job.finished_at = time.time()
                    self._emit({"type": "job", "job": job.to_dict()})
                    continue
                await self._process(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # 兜底，保证 worker 不退出
                self._fail(job, f"内部错误：{type(exc).__name__}")
            finally:
                self.queue.task_done()

    async def _process(self, job: DownloadJob) -> None:
        assert self._client is not None
        job.status = "resolving"
        job.started_at = time.time()
        self._emit({"type": "job", "job": job.to_dict()})

        prefer_lossless = job.quality_pref != "standard"
        try:
            target = await asyncio.wait_for(
                resolve_with_fallback(
                    self._client, job.track, prefer_lossless=prefer_lossless
                ),
                timeout=90,
            )
        except asyncio.TimeoutError:
            self._fail(job, "解析下载地址超时，请稍后重试")
            return
        except Exception as exc:
            self._fail(job, str(exc) or "没有取到可下载地址")
            return

        if job.cancel_event.is_set():
            self._cancel(job)
            return
        if job.quality_pref == "lossless" and not target.is_lossless:
            job.note = f"该曲目无损不可用，已取最高音质 {quality_label(target.quality)}"

        job.quality = target.quality
        job.ext = target.ext
        job.provider = target.provider
        job.bytes_total = target.size
        job.status = "downloading"
        self._emit({"type": "job", "job": job.to_dict()})

        save_dir = Path(self.library.settings().get("save_dir") or MUSIC_DIR).expanduser()
        save_dir.mkdir(parents=True, exist_ok=True)
        filename = track_filename(job.track.artists, job.track.title, target.ext)
        final_path = unique_path(save_dir, filename)
        # 保留真实扩展名，mutagen 靠后缀选择解析器
        part_path = final_path.with_name(f"{final_path.stem}.part{final_path.suffix}")

        try:
            size = await self._stream_to_file(job, target, part_path)
        except DownloadCancelled:
            part_path.unlink(missing_ok=True)
            self._cancel(job)
            return
        except Exception as exc:
            part_path.unlink(missing_ok=True)
            if job.cancel_event.is_set():
                self._cancel(job)
            else:
                self._fail(job, str(exc) or "下载失败")
            return

        if target.ext != job.ext:
            # 服务器实际返回的容器与 URL 后缀不一致时，以真实格式为准
            job.ext = target.ext
            final_path = unique_path(
                save_dir, track_filename(job.track.artists, job.track.title, target.ext)
            )

        if job.cancel_event.is_set():
            part_path.unlink(missing_ok=True)
            self._cancel(job)
            return

        # 有些站点会返回 10~30 秒试听片段，不能当完整歌曲收进曲库
        actual_duration = read_duration(part_path)
        if job.track.duration >= 30 and actual_duration:
            short_limit = min(job.track.duration * 0.6, job.track.duration - 15)
            if actual_duration < short_limit:
                part_path.unlink(missing_ok=True)
                self._fail(
                    job,
                    f"只拿到 {actual_duration:.0f} 秒试听片段（完整 {job.track.duration} 秒），已丢弃",
                )
                return
            if actual_duration and size * 8 / actual_duration < 48_000:
                part_path.unlink(missing_ok=True)
                self._fail(job, "音频码率异常，疑似试听片段或错误文件，已丢弃")
                return

        job.status = "tagging"
        job.bytes_done = size
        job.bytes_total = size
        self._emit({"type": "job", "job": job.to_dict()})

        cover, _ = await resolve_cover(self._client, job.track)
        lyric_payload = {"lrc": "", "translated": False}
        try:
            lyric_payload = await asyncio.wait_for(
                self.lyrics.get(self._client, job.track), timeout=15
            )
        except Exception:
            pass
        lrc = str(lyric_payload.get("lrc") or "")
        embed_metadata(part_path, job.track, lrc, cover)
        part_path.replace(final_path)
        save_lrc(final_path, lrc)
        save_cover(final_path, cover)
        size = final_path.stat().st_size

        item = self.library.add(
            uid=job.track.uid,
            source=job.track.source,
            source_id=job.track.source_id,
            title=job.track.title,
            artists=job.track.artists,
            album=job.track.album,
            quality=job.quality,
            ext=target.ext,
            path=final_path,
            size=size,
            duration=job.track.duration,
            cover_url=job.track.cover_url,
            provider=target.provider,
            lyrics=bool(lrc.strip()),
        )
        job.path = str(final_path)
        job.status = "done"
        job.finished_at = time.time()
        job.speed = 0.0
        self._emit({"type": "job", "job": job.to_dict()})
        self._emit({"type": "library", "item": item})

    async def _stream_to_file(
        self, job: DownloadJob, target: AudioTarget, part_path: Path
    ) -> int:
        assert self._client is not None
        request = self._client.build_request(
            "GET",
            target.url,
            headers={**(target.headers or {}), "Accept": "*/*"},
            timeout=httpx.Timeout(60.0, connect=15.0, read=60.0),
        )
        response = await self._client.send(request, stream=True)
        try:
            if response.status_code >= 400:
                raise FetchError(f"音频地址返回 HTTP {response.status_code}")
            content_type = response.headers.get("Content-Type", "").lower()
            total = int(response.headers.get("Content-Length") or 0) or target.size
            job.bytes_total = total
            written = 0
            head = b""
            last_emit = 0.0
            speed_window: list[tuple[float, int]] = [(time.monotonic(), 0)]
            with part_path.open("wb") as handle:
                async for chunk in response.aiter_bytes(DOWNLOAD_CHUNK):
                    if job.cancel_event.is_set():
                        raise DownloadCancelled
                    if not chunk:
                        continue
                    if len(head) < 64:
                        head += chunk[: 64 - len(head)]
                        if len(head) >= 16:
                            detected = sniff_ext(head)
                            if detected and target.ext == "mp3":
                                target.ext = detected
                            if not detected and (
                                _suspicious_payload(content_type, head)
                            ):
                                raise FetchError("下载到的内容不是音频（解析地址已失效）")
                    handle.write(chunk)
                    written += len(chunk)
                    job.bytes_done = written
                    now = time.monotonic()
                    speed_window.append((now, written))
                    speed_window = [item for item in speed_window if now - item[0] <= 2.0]
                    if len(speed_window) >= 2:
                        elapsed = speed_window[-1][0] - speed_window[0][0]
                        if elapsed > 0.2:
                            job.speed = (speed_window[-1][1] - speed_window[0][1]) / elapsed
                    if now - last_emit >= 0.35:
                        last_emit = now
                        self._emit({"type": "job", "job": job.to_dict()})
            if written < 32 * 1024:
                raise FetchError("文件太小，可能只拿到了试听片段或错误页")
            return written
        finally:
            await response.aclose()

    def _fail(self, job: DownloadJob, message: str) -> None:
        job.status = "failed"
        job.error = message
        job.finished_at = time.time()
        job.speed = 0.0
        self._emit({"type": "job", "job": job.to_dict()})

    def _cancel(self, job: DownloadJob) -> None:
        job.status = "canceled"
        job.finished_at = time.time()
        job.speed = 0.0
        self._emit({"type": "job", "job": job.to_dict()})
