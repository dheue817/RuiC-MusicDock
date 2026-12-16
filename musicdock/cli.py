"""命令行入口：启动服务、终端搜索、终端下载。"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import __version__
from .config import APP_CN, APP_NAME, HOST, PORT, ensure_dirs
from .download import DownloadManager
from .http import make_client
from .library import Library
from .lyrics import LyricsService
from .search import SearchService
from .sources import DEFAULT_KEYS
from .textutils import format_duration


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="musicdock", description=f"{APP_NAME}（{APP_CN}）命令行"
    )
    parser.add_argument("--version", action="version", version=f"musicdock {__version__}")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="启动 Web 服务")
    serve.add_argument("--host", default=HOST)
    serve.add_argument("--port", type=int, default=PORT)
    serve.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    serve.add_argument(
        "--log-file",
        default="",
        help="把服务日志追加写入文件（Windows 计划任务自启时用）",
    )

    search = sub.add_parser("search", help="在终端搜索")
    search.add_argument("keyword")
    search.add_argument("--sources", default=",".join(DEFAULT_KEYS))
    search.add_argument("--limit", type=int, default=8)

    download = sub.add_parser("download", help="搜索并下载第一首（或指定序号）")
    download.add_argument("keyword")
    download.add_argument("--sources", default=",".join(DEFAULT_KEYS))
    download.add_argument("--limit", type=int, default=8)
    download.add_argument("--index", type=int, default=0, help="从 0 开始的结果序号")
    download.add_argument(
        "--quality", default="lossless", choices=["lossless", "best", "standard"]
    )
    return parser


def _force_utf8_stdio() -> None:
    """Windows 控制台/重定向默认走 GBK，统一成 UTF-8 并容错。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def _redirect_output(path: str) -> None:
    """把 stdout/stderr 接到文件；pythonw 启动时本来就没有控制台。"""
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    stream = open(target, "a", encoding="utf-8", buffering=1)
    sys.stdout = stream
    sys.stderr = stream


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    ensure_dirs()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in {None, "serve"}:
        return _serve(
            getattr(args, "host", HOST),
            getattr(args, "port", PORT),
            getattr(args, "no_open", False),
            getattr(args, "log_file", ""),
        )
    if args.command == "search":
        return asyncio.run(_search(args.keyword, args.sources, args.limit))
    if args.command == "download":
        return asyncio.run(
            _download(args.keyword, args.sources, args.limit, args.index, args.quality)
        )
    parser.print_help()
    return 1


def _serve(host: str, port: int, no_open: bool, log_file: str = "") -> int:
    if log_file:
        _redirect_output(log_file)
    elif sys.stdout is None:  # pythonw 启动：没有控制台，日志丢到空设备
        _redirect_output(os.devnull)

    import uvicorn

    url = f"http://{'127.0.0.1' if host in {'0.0.0.0', '::'} else host}:{port}"
    print(f"{APP_NAME} · {APP_CN}  v{__version__}")
    print(f"服务地址：{url}")
    if not no_open:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    try:
        uvicorn.run("musicdock.api:app", host=host, port=port, log_level="info")
    except KeyboardInterrupt:
        print("\n已停止。")
    return 0


async def _search(keyword: str, sources: str, limit: int) -> int:
    keys = [item.strip() for item in sources.split(",") if item.strip()]
    service = SearchService()
    async with make_client() as client:
        payload = await service.search_all(client, keyword, keys, limit)
    rows: list[dict] = []
    for result in payload["results"].values():
        rows.extend(result["tracks"])
    if not rows:
        print("没有找到结果。")
        return 2
    print(f"\n搜索「{keyword}」，共 {len(rows)} 条：\n")
    header = f"{'#':>3}  {'音源':<10} {'标题':<32} {'歌手':<18} {'时长':>6} {'音质':<6}"
    print(header)
    print("-" * 92)
    for index, track in enumerate(rows):
        title = _ellipsis(track["title"], 30)
        artists = _ellipsis(track["artist_text"], 16)
        print(
            f"{index:>3}  {track['source']:<10} {title:<32} {artists:<18} "
            f"{format_duration(track['duration']):>6} {track['max_quality_label']:<6}"
        )
    print()
    return 0


async def _download(
    keyword: str, sources: str, limit: int, index: int, quality: str
) -> int:
    keys = [item.strip() for item in sources.split(",") if item.strip()]
    library = Library()
    search_service = SearchService()
    manager = DownloadManager(
        library=library,
        search=search_service,
        lyrics=LyricsService(),
        concurrency=int(library.settings().get("concurrency", "2") or 2),
    )
    await manager.start()
    try:
        async with make_client() as client:
            payload = await search_service.search_all(client, keyword, keys, limit)
        tracks = []
        for result in payload["results"].values():
            for item in result["tracks"]:
                track = search_service.get(item["uid"])
                if track:
                    tracks.append(track)
        if not tracks:
            print("没有找到结果。")
            return 2
        if index < 0 or index >= len(tracks):
            print(f"序号超出范围（0-{len(tracks) - 1}）。")
            return 2
        track = tracks[index]
        print(f"准备下载：{track.artist_text} - {track.title}（{track.max_quality_label}）")
        jobs = manager.enqueue([track], quality)
        job_id = jobs[0]["id"]
        last_line = ""
        while True:
            job = manager.jobs.get(job_id)
            if not job:
                break
            if job.status in {"done", "failed", "canceled"}:
                break
            if job.status == "downloading":
                total = job.bytes_total or 0
                percent = (job.bytes_done / total * 100) if total else 0
                line = (
                    f"\r下载中 {percent:5.1f}%  "
                    f"{job.bytes_done / 1024 / 1024:6.1f}MB  "
                    f"{job.speed / 1024 / 1024:5.1f}MB/s"
                )
            else:
                line = f"\r{job.status}…"
            if line != last_line:
                print(line, end="", flush=True)
                last_line = line
            await asyncio.sleep(0.4)
        print()
        job = manager.jobs.get(job_id)
        if not job:
            print("任务丢失。")
            return 1
        if job.status == "done":
            print(f"完成：{job.path}（{job.quality_label}）")
            if job.note:
                print(f"提示：{job.note}")
            return 0
        print(f"失败：{job.error}")
        return 1
    finally:
        await manager.stop()


def _ellipsis(text: str, width: int) -> str:
    text = text or ""
    return text if len(text) <= width else text[: width - 1] + "…"


if __name__ == "__main__":
    sys.exit(main())
