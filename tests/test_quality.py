from musicdock.quality import (
    ext_from_mime,
    normalize_ext,
    normalize_quality,
    quality_from,
    quality_label,
    quality_rank,
)


def test_normalize_quality_recognizes_site_vocabulary():
    assert normalize_quality("FLAC") == "flac"
    assert normalize_quality("无损") == "flac"
    assert normalize_quality("999000") == "flac"
    assert normalize_quality("320kmp3") == "320k"
    assert normalize_quality("MP3H") == "unknown"
    assert normalize_quality("128") == "128k"
    assert normalize_quality("192000") == "192k"


def test_quality_rank_orders_lossless_above_lossy():
    assert quality_rank("flac") > quality_rank("320k") > quality_rank("192k") > quality_rank("128k")


def test_quality_label_is_human_readable():
    assert quality_label("flac") == "无损"
    assert quality_label("320k") == "320K"
    assert quality_label("bogus") == "未知"


def test_quality_from_extension_wins_over_bitrate():
    assert quality_from("flac", 128) == "flac"
    assert quality_from("mp3", 320) == "320k"
    assert quality_from("mp3", 128) == "128k"


def test_extension_helpers():
    assert normalize_ext(".FLAC") == "flac"
    assert normalize_ext("oga") == "ogg"
    assert ext_from_mime("audio/x-flac") == "flac"
    assert ext_from_mime("audio/mpeg") == "mp3"
    assert ext_from_mime("text/html", fallback="flac") == "flac"
