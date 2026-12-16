"""专辑封面：格式识别、落盘、读取与下载接口。"""

from pathlib import Path

from fastapi.testclient import TestClient

from musicdock.api import create_app
from musicdock.cover import cover_extension, cover_mime, save_cover
from musicdock.tagging import read_cover

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 64


def test_cover_extension_and_mime():
    assert cover_extension(JPEG) == "jpg"
    assert cover_extension(PNG) == "png"
    assert cover_extension(WEBP) == "webp"
    assert cover_extension(b"<html>not an image") == ""
    assert cover_mime("jpg") == "image/jpeg"
    assert cover_mime("png") == "image/png"
    assert cover_mime("") == "image/jpeg"


def test_save_cover_beside_audio(tmp_path: Path):
    audio = tmp_path / "歌手 - 歌名.flac"
    audio.write_bytes(b"fLaC")
    target = save_cover(audio, PNG)
    assert target == tmp_path / "歌手 - 歌名.png"
    assert target.read_bytes() == PNG
    assert save_cover(audio, b"not an image") is None


def test_read_cover_without_cover(tmp_path: Path):
    path = tmp_path / "empty.mp3"
    path.write_bytes(b"ID3" + b"\x00" * 200)
    assert read_cover(path) == b""
    assert read_cover(tmp_path / "missing.mp3") == b""


def test_library_cover_endpoint(tmp_path: Path):
    app = create_app()
    with TestClient(app) as client:
        library = app.state.library
        audio = tmp_path / "sample.mp3"
        audio.write_bytes(b"ID3" + b"\x00" * 997)
        item = library.add(
            uid="test:cover",
            source="audius",
            source_id="cover-1",
            title="没有封面的歌",
            artists=["测试歌手"],
            album="",
            quality="320k",
            ext="mp3",
            path=audio,
            size=1000,
            duration=3,
            cover_url="",
            provider="单元测试",
            lyrics=False,
        )
        assert client.get(f"/api/library/{item['id']}/cover").status_code == 404
        assert client.get("/api/library/999999/cover").status_code == 404
