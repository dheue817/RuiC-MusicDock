"""跨平台动作与 Windows 自启参数的单元测试。"""

from pathlib import Path

from musicdock.cli import build_parser
from musicdock.platform_utils import open_folder_command, reveal_command


def test_reveal_command_per_platform(tmp_path: Path):
    path = tmp_path / "song.mp3"

    darwin = reveal_command(path, "darwin")
    assert darwin is not None and darwin[:2] == ["open", "-R"] and darwin[2] == str(path)

    windows = reveal_command(path, "win32")
    assert windows is not None
    assert windows[0] == "explorer"
    # explorer 只认 /select,<路径> 连写，不能拆成两个参数
    assert windows[1] == f"/select,{path}"

    assert reveal_command(path, "linux") == ["xdg-open", str(path.parent)]
    assert reveal_command(path, "freebsd") is None


def test_open_folder_command_per_platform(tmp_path: Path):
    assert open_folder_command(tmp_path, "darwin") == ["open", str(tmp_path)]
    # Windows 用 os.startfile，不拼命令
    assert open_folder_command(tmp_path, "win32") is None
    assert open_folder_command(tmp_path, "linux") == ["xdg-open", str(tmp_path)]
    assert open_folder_command(tmp_path, "freebsd") is None


def test_serve_accepts_log_file(tmp_path: Path):
    args = build_parser().parse_args(
        ["serve", "--no-open", "--log-file", str(tmp_path / "musicdock.log")]
    )
    assert args.no_open is True
    assert str(args.log_file).endswith("musicdock.log")
