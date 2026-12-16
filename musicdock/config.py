"""运行期配置。

所有路径都可以用环境变量覆盖，方便把服务放到别的目录或容器里跑：

- MUSICDOCK_HOME      状态目录（曲库数据库、缓存），默认 ~/.musicdock
- MUSICDOCK_MUSIC_DIR 下载目录，默认 ~/Music/MusicDock
- MUSICDOCK_HOST      监听地址，默认 127.0.0.1
- MUSICDOCK_PORT      监听端口，默认 8765
- MUSICDOCK_MIRRORS   设为 0 可完全关闭第三方聚合镜像（只走官方公开接口）
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "MusicDock"
APP_CN = "音乐坞"
VERSION = "1.0.0"


def _path_from_env(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    return Path(raw).expanduser().resolve() if raw else default


HOME_DIR: Path = _path_from_env("MUSICDOCK_HOME", Path.home() / ".musicdock")
MUSIC_DIR: Path = _path_from_env("MUSICDOCK_MUSIC_DIR", Path.home() / "Music" / "MusicDock")
DB_PATH: Path = HOME_DIR / "library.db"
CACHE_DIR: Path = HOME_DIR / "cache"

HOST = os.getenv("MUSICDOCK_HOST", "127.0.0.1")
PORT = int(os.getenv("MUSICDOCK_PORT", "8765"))
MIRRORS_ENABLED = os.getenv("MUSICDOCK_MIRRORS", "1") not in {"0", "false", "False"}

# 单次搜索每个音源最多返回多少条；也会被请求参数限制。
SEARCH_LIMIT = 12
SEARCH_TIMEOUT = 12.0
HTTP_TIMEOUT = 20.0
DOWNLOAD_CHUNK = 256 * 1024
MAX_COVER_BYTES = 6 * 1024 * 1024
MAX_FILENAME_BYTES = 180


def ensure_dirs() -> None:
    for directory in (HOME_DIR, MUSIC_DIR, CACHE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
