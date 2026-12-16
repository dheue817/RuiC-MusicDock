from musicdock.playlist import detect_playlist


def test_detects_netease_playlist():
    assert detect_playlist("https://music.163.com/#/playlist?id=7583298906") == (
        "netease",
        "7583298906",
    )
    assert detect_playlist("https://music.163.com/playlist/123456") == ("netease", "123456")


def test_detects_kuwo_playlist():
    assert detect_playlist("https://www.kuwo.cn/playlist_detail/2358858706") == (
        "kuwo",
        "2358858706",
    )


def test_detects_qq_playlist():
    assert detect_playlist("https://y.qq.com/n/ryqq_v2/playlist/8740590963") == (
        "qq",
        "8740590963",
    )


def test_rejects_unknown_url():
    assert detect_playlist("https://example.com/playlist?id=1") is None
