"""下载前的错误页判定：以文件头为准，Content-Type 只作参考。"""

from musicdock.download import _suspicious_payload


def test_accepts_audio_even_when_content_type_is_html():
    # Jamendo 用 text/html 声明真正的 MP3
    assert _suspicious_payload("text/html; charset=utf-8", b"ID3\x04\x00\x00\x00\x00Qz") is False
    assert _suspicious_payload("text/html", b"fLaC\x00\x00\x00\x22") is False
    assert _suspicious_payload("application/json", b"OggS\x00\x02") is False


def test_rejects_html_and_json_error_pages():
    assert _suspicious_payload("text/html", b"<!DOCTYPE html><html>") is True
    assert _suspicious_payload("application/json", b'{"error":"not found"}') is True
    # 站点把错误页标成 octet-stream 时，也要能靠内容认出来
    assert _suspicious_payload("application/octet-stream", b"  <html><body>") is True


def test_plain_binary_without_magic_is_not_flagged():
    assert _suspicious_payload("application/octet-stream", b"\x00\x01\x02\x03" * 8) is False
