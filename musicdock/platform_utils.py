"""跨平台的小动作：在文件管理器里定位文件、打开下载目录。

- macOS：`open -R` 定位、`open` 打开目录
- Windows：`explorer /select,<路径>` 定位，打开目录用 `os.startfile`
- Linux：没有统一的「选中文件」，定位就退化成打开所在目录
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def reveal_command(path: Path, platform: str | None = None) -> list[str] | None:
    """「在文件管理器里选中这个文件」的命令；无实现时返回 None。"""
    platform = platform or sys.platform
    if platform == "darwin":
        return ["open", "-R", str(path)]
    if platform.startswith("win"):
        # explorer 要求 /select, 和路径连写，不能拆成两个参数
        return ["explorer", f"/select,{path}"]
    if platform.startswith("linux"):
        return ["xdg-open", str(path.parent)]
    return None


def open_folder_command(path: Path, platform: str | None = None) -> list[str] | None:
    """「打开目录」的命令；Windows 返回 None，改用 os.startfile。"""
    platform = platform or sys.platform
    if platform == "darwin":
        return ["open", str(path)]
    if platform.startswith("win"):
        return None
    if platform.startswith("linux"):
        return ["xdg-open", str(path)]
    return None


def reveal_path(path: Path) -> None:
    command = reveal_command(path)
    if command is None:
        raise OSError(f"当前系统不支持定位文件：{sys.platform}")
    subprocess.Popen(command)


def open_folder(path: Path) -> None:
    command = open_folder_command(path)
    if command is not None:
        subprocess.Popen(command)
        return
    if sys.platform.startswith("win") and hasattr(os, "startfile"):
        os.startfile(str(path))  # type: ignore[attr-defined]
        return
    raise OSError(f"当前系统不支持打开目录：{sys.platform}")
