"""音频元数据与封面写入。失败不影响下载本身。"""

from __future__ import annotations

from pathlib import Path

from .models import Track


def read_duration(path: Path) -> float:
    """读取真实音频时长；读不出返回 0。"""
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(str(path))
        if audio is not None and getattr(audio, "info", None) is not None:
            return float(audio.info.length or 0)
    except Exception:
        return 0.0
    return 0.0


def read_cover(path: Path) -> bytes:
    """从已下载的文件里读内嵌封面，读不到返回 b""。"""
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(str(path))
    except Exception:
        return b""
    if audio is None:
        return b""
    tags = getattr(audio, "tags", None)
    if tags is not None:
        getall = getattr(tags, "getall", None)
        if callable(getall):
            try:
                frames = getall("APIC")
            except Exception:
                frames = []
            if frames:
                return bytes(getattr(frames[0], "data", b"") or b"")
        try:
            if "covr" in tags:
                covers = tags["covr"]
                if covers:
                    return bytes(covers[0])
        except (TypeError, KeyError):
            pass
    pictures = getattr(audio, "pictures", None) or []
    if pictures:
        return bytes(getattr(pictures[0], "data", b"") or b"")
    return b""


def read_lyrics(path: Path) -> str:
    """从已下载的文件里读内嵌歌词，读不到返回空串。"""
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(str(path))
    except Exception:
        return ""
    tags = getattr(audio, "tags", None)
    if audio is None or tags is None:
        return ""
    getall = getattr(tags, "getall", None)
    if callable(getall):
        try:
            frames = getall("USLT")
        except Exception:
            frames = []
        if frames:
            return str(getattr(frames[0], "text", "") or "").strip()
    for key in ("lyrics", "LYRICS", "©lyr", "unsyncedlyrics", "UNSYNCEDLYRICS"):
        try:
            value = tags.get(key)
        except Exception:
            continue
        if not value:
            continue
        if isinstance(value, list):
            value = value[0]
        text = str(value).strip()
        if text:
            return text
    return ""


def _cover_mime(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def embed_metadata(
    path: Path, track: Track, lyrics: str = "", cover: bytes = b""
) -> bool:
    """把标题、艺术家、专辑、封面、歌词写进文件标签。"""
    ext = path.suffix.lower()
    mime = _cover_mime(cover) if cover else None
    try:
        if ext == ".mp3":
            return _write_mp3(path, track, lyrics, cover, mime)
        if ext == ".flac":
            return _write_flac(path, track, lyrics, cover, mime)
        if ext in {".m4a", ".mp4"}:
            return _write_mp4(path, track, lyrics, cover, mime)
        if ext in {".ogg", ".oga"}:
            return _write_ogg(path, track, lyrics, cover, mime)
    except Exception:
        return False
    return False


def _write_mp3(
    path: Path, track: Track, lyrics: str, cover: bytes, mime: str | None
) -> bool:
    from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, USLT

    tags = ID3()
    tags.add(TIT2(encoding=3, text=track.title))
    tags.add(TPE1(encoding=3, text=track.artist_text))
    if track.album:
        tags.add(TALB(encoding=3, text=track.album))
    if cover and mime:
        tags.add(
            APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover)
        )
    if lyrics:
        tags.add(USLT(encoding=3, lang="chi", desc="", text=lyrics))
    tags.save(str(path))
    return True


def _write_flac(
    path: Path, track: Track, lyrics: str, cover: bytes, mime: str | None
) -> bool:
    from mutagen.flac import FLAC, Picture

    audio = FLAC(str(path))
    audio["TITLE"] = track.title
    audio["ARTIST"] = track.artist_text
    if track.album:
        audio["ALBUM"] = track.album
    if lyrics:
        audio["LYRICS"] = lyrics
    if cover and mime:
        picture = Picture()
        picture.type = 3
        picture.mime = mime
        picture.desc = "Cover"
        picture.data = cover
        audio.add_picture(picture)
    audio.save()
    return True


def _write_mp4(
    path: Path, track: Track, lyrics: str, cover: bytes, mime: str | None
) -> bool:
    from mutagen.mp4 import MP4, MP4Cover

    audio = MP4(str(path))
    audio["\xa9nam"] = [track.title]
    audio["\xa9ART"] = [track.artist_text]
    if track.album:
        audio["\xa9alb"] = [track.album]
    if lyrics:
        audio["\xa9lyr"] = [lyrics]
    if cover and mime:
        fmt = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
        audio["covr"] = [MP4Cover(cover, imageformat=fmt)]
    audio.save()
    return True


def _write_ogg(
    path: Path, track: Track, lyrics: str, cover: bytes, mime: str | None
) -> bool:
    from mutagen.oggvorbis import OggVorbis

    audio = OggVorbis(str(path))
    audio["title"] = track.title
    audio["artist"] = track.artist_text
    if track.album:
        audio["album"] = track.album
    if lyrics:
        audio["lyrics"] = lyrics
    audio.save()
    return True


def save_lrc(path: Path, lrc: str) -> Path | None:
    if not lrc.strip():
        return None
    target = path.with_suffix(".lrc")
    try:
        target.write_text(lrc, encoding="utf-8")
        return target
    except OSError:
        return None
