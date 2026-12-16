from pathlib import Path

from musicdock.models import Track
from musicdock.textutils import sanitize_filename, track_filename, unique_path


def test_sanitize_filename_removes_path_characters():
    assert sanitize_filename('A/B:C*D?E"F<G>H|I') == "A B C D E F G H I"


def test_sanitize_filename_strips_emoji_and_trims():
    assert sanitize_filename("  🎵 晴天 . ") == "晴天"
    assert sanitize_filename("   ") == "未命名"


def test_sanitize_filename_avoids_windows_reserved_names():
    # Windows 不允许把 CON/NUL/COM1 这类名字当文件名
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("nul.mp3") == "_nul.mp3"
    assert sanitize_filename("COM1") == "_COM1"
    assert sanitize_filename("lpt9.wav") == "_lpt9.wav"
    assert sanitize_filename("コンサート") == "コンサート"


def test_sanitize_filename_caps_utf8_bytes():
    name = sanitize_filename("歌" * 200)
    assert len(name.encode("utf-8")) <= 180
    assert name


def test_track_filename_joins_artists():
    assert track_filename(["周杰伦", "温岚"], "屋顶", ".flac") == "周杰伦、温岚 - 屋顶.flac"


def test_unique_path_does_not_overwrite(tmp_path: Path):
    first = tmp_path / "song.flac"
    first.write_bytes(b"a")
    second = unique_path(tmp_path, "song.flac")
    assert second.name == "song (1).flac"


def test_track_public_dict_hides_source_internals():
    track = Track(
        source="netease",
        source_id="123",
        title="晴天",
        artists=["周杰伦"],
        qualities=["128k", "flac", "320k"],
        extra={"vkey": "secret"},
    )
    payload = track.to_dict()
    assert track.uid == "netease:123"
    assert payload["max_quality"] == "flac"
    assert payload["lossless"] is True
    assert "extra" not in payload
    assert "vkey" not in payload


def test_track_falls_back_when_artist_missing():
    track = Track(source="kuwo", source_id="1", title="", artists=[])
    assert track.title == "未知曲目"
    assert track.artist_text == "未知艺术家"
