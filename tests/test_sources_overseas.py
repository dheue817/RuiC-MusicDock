"""海外音源适配器的解析逻辑单元测试（不联网）。"""

import pytest

from musicdock.sources import BY_KEY, DEFAULT_KEYS
from musicdock.sources.base import SourceError
from musicdock.sources.fma import (
    build_target,
    extract_cover_url,
    extract_track_info,
    parse_search_page,
)
from musicdock.sources.internetarchive import build_tracks, normalize_files
from musicdock.sources.jamendo import call_token, cover_url, pick_stream

FMA_SEARCH = """\
<div class="play-item" data-track-info='{"id":"34437","url":"https:\\/\\/freemusicarchive.org\\/music\\/a\\/b\\/c\\/",
"title":"Off To Sleep","artistName":"Homemade-LoFi-Psych","playbackUrl":"https:\\/\\/freemusicarchive.org\\/track\\/c\\/stream\\/"}'><span>Off To Sleep</span><span>Psych-Rock</span><span>06:15</span></div>
<div class="play-item" data-track-info='{"id":"66189","url":"https:\\/\\/freemusicarchive.org\\/music\\/d\\/e\\/f\\/",
"title":"Don&#39;t Stop","artistName":"Someone","playbackUrl":"https:\\/\\/freemusicarchive.org\\/track\\/f\\/stream\\/"}'><span>Don't Stop</span><span>03:42</span></div>
"""

FMA_TRACK = """\
<div class="play-item" data-track-info='{"id":"34437","title":"Off To Sleep","artistName":"Homemade-LoFi-Psych",
"albumTitle":"HLFP","fileUrl":"https:\\/\\/files.freemusicarchive.org\\/a\\/off_to_sleep.flac"}'></div>
"""


def test_jamendo_call_token_format():
    token = call_token("/api/search")
    assert token.startswith("$")
    assert token.endswith("~")
    digest, nonce = token[1:-1].split("*")
    assert len(digest) == 40 and float(nonce) > 0


def test_jamendo_cover_prefers_large():
    item = {
        "cover": {
            "small": {"size300": "https://img/small300"},
            "big": {"size300": "https://img/big300", "size600": "https://img/big600"},
        }
    }
    assert cover_url(item) == "https://img/big600"
    assert cover_url({}) == ""


def test_jamendo_pick_stream_prefers_download_then_stream():
    payload = [
        {
            "stream": {"mp32": "https://cdn/stream32"},
            "download": {"mp3": "https://cdn/download"},
        }
    ]
    chosen = pick_stream(payload)
    assert chosen["url"] == "https://cdn/download"
    assert chosen["quality"] == "128k"

    only_stream = pick_stream([{"stream": {"mp3": "https://cdn/stream"}}])
    assert only_stream["url"] == "https://cdn/stream"
    assert pick_stream([]) is None
    assert pick_stream([{"stream": {}}]) is None


def test_fma_parse_search_page():
    tracks = parse_search_page(FMA_SEARCH, limit=10)
    assert [track.source_id for track in tracks] == ["34437", "66189"]
    assert tracks[0].duration == 375
    assert tracks[1].duration == 222
    assert tracks[1].title == "Don't Stop"
    assert tracks[0].extra["page"].startswith("https://freemusicarchive.org/")


def test_fma_extract_track_info_and_target():
    info = extract_track_info(FMA_TRACK, "34437")
    assert info["fileUrl"].endswith(".flac")
    target = build_target(info)
    assert (target.ext, target.quality) == ("flac", "flac")

    mp3 = build_target({"fileUrl": "https://files.example/track.mp3"})
    assert (mp3.ext, mp3.quality) == ("mp3", "320k")

    with pytest.raises(SourceError):
        build_target({"fileUrl": ""})


def test_ia_normalize_files_keeps_best_per_song():
    files = [
        {"name": "01_intro.flac", "format": "Flac", "size": "100", "length": "61.5"},
        {"name": "01_intro.mp3", "format": "VBR MP3", "size": "50", "length": "61.5"},
        {"name": "02_outro.mp3", "format": "VBR MP3", "size": "40", "length": "1:02:03"},
        {"name": "cover.jpg", "format": "JPEG", "size": "10"},
        {"name": "track_spectrogram.png", "format": "PNG", "size": "10"},
        {"name": "preview_64kb.mp3", "format": "64Kbps MP3", "size": "10"},
    ]
    picked = normalize_files(files)
    assert [item["name"] for item in picked] == ["01_intro.flac", "02_outro.mp3"]
    assert picked[1]["duration"] == 3723


def test_ia_build_tracks_titles_and_qualities():
    files = normalize_files(
        [
            {"name": "01_intro.flac", "format": "Flac", "size": "100", "length": "61.5"},
            {"name": "02_outro.mp3", "format": "VBR MP3", "size": "40", "length": "120"},
        ]
    )
    tracks = build_tracks("demo-item", "Demo Album", "Some Artist", files, limit=5)
    assert len(tracks) == 2
    assert tracks[0].lossless is True
    assert tracks[1].lossless is False
    assert tracks[0].title == "Demo Album · 01 intro"
    assert tracks[0].artists == ["Some Artist"]
    assert tracks[0].extra["file"] == "01_intro.flac"
    assert tracks[0].cover_url == "https://archive.org/services/img/demo-item"

    single = build_tracks("solo", "Solo Song", "", files[:1], limit=5)
    assert single[0].title == "Solo Song"
    assert single[0].artists == ["Internet Archive"]


def test_ia_quality_comes_from_size_and_duration():
    files = normalize_files(
        [{"name": "t.mp3", "format": "VBR MP3", "size": "6963270", "length": "174.08"}]
    )
    track = build_tracks("x", "T", "A", files, limit=1)[0]
    assert track.qualities == ["320k"]
    assert track.extra["bitrate"] == 320
    assert track.duration == 174


def test_overseas_sources_registered():
    assert {"jamendo", "fma", "internetarchive"} <= set(BY_KEY)
    assert BY_KEY["jamendo"].default_enabled and BY_KEY["fma"].default_enabled
    assert BY_KEY["internetarchive"].default_enabled is False
    assert BY_KEY["fma"].supports_lossless is True
    assert "jamendo" in DEFAULT_KEYS and "fma" in DEFAULT_KEYS
    assert "internetarchive" not in DEFAULT_KEYS


def test_fma_extract_cover_prefers_original_file():
    markup = (
        '<img src="https://freemusicarchive.org/image/?file=images%2Falbums%2Fa.jpg'
        '&amp;width=400&amp;height=400&amp;type=album">'
    )
    assert extract_cover_url(markup) == (
        "https://files.freemusicarchive.org/storage-freemusicarchive-org/images/albums/a.jpg"
    )
    assert extract_cover_url("<p>没有图</p>") == ""
