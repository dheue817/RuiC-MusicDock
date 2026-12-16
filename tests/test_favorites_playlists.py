"""我的收藏与播放列表 API 测试。"""

from fastapi.testclient import TestClient

from musicdock.api import create_app

TRACK_A = {
    "uid": "netease:1001",
    "source": "netease",
    "source_id": "1001",
    "title": "收藏测试曲目甲",
    "artists": ["测试歌手"],
    "album": "测试专辑",
    "duration": 200,
    "cover_url": "",
    "qualities": ["320k"],
}
TRACK_B = {
    "uid": "kuwo:2002",
    "source": "kuwo",
    "source_id": "2002",
    "title": "收藏测试曲目乙",
    "artists": ["测试歌手"],
    "album": "",
    "duration": 180,
    "cover_url": "",
    "qualities": ["128k"],
}


def test_favorites_roundtrip():
    app = create_app()
    with TestClient(app) as client:
        client.delete(f"/api/favorites/{TRACK_A['uid']}")
        created = client.post(
            "/api/favorites", json={"uid": TRACK_A["uid"], "track": TRACK_A}
        )
        assert created.status_code == 200
        assert created.json()["uid"] == TRACK_A["uid"]

        listing = client.get("/api/favorites").json()
        assert TRACK_A["uid"] in listing["uids"]
        assert any(item["uid"] == TRACK_A["uid"] for item in listing["items"])

        removed = client.delete(f"/api/favorites/{TRACK_A['uid']}")
        assert removed.status_code == 200
        assert TRACK_A["uid"] not in client.get("/api/favorites").json()["uids"]


def test_playlist_order_and_tracks():
    app = create_app()
    with TestClient(app) as client:
        created = client.post(
            "/api/playlists",
            json={"name": "顺序播放测试", "items": [TRACK_A, TRACK_B]},
        )
        assert created.status_code == 200
        playlist = created.json()["playlist"]
        playlist_id = playlist["id"]
        try:
            # 顺序播放依赖 position 顺序：加入顺序即播放顺序
            assert [t["uid"] for t in playlist["tracks"]] == [
                TRACK_A["uid"],
                TRACK_B["uid"],
            ]

            # 重复添加不产生重复曲目
            again = client.post(
                f"/api/playlists/{playlist_id}/tracks", json={"items": [TRACK_A]}
            )
            assert again.status_code == 200
            assert again.json()["added"] == 0

            detail = client.get(f"/api/playlists/{playlist_id}").json()["playlist"]
            assert detail["track_count"] == 2

            removed = client.delete(
                f"/api/playlists/{playlist_id}/tracks/{TRACK_B['uid']}"
            )
            assert removed.status_code == 200
            detail = client.get(f"/api/playlists/{playlist_id}").json()["playlist"]
            assert [t["uid"] for t in detail["tracks"]] == [TRACK_A["uid"]]
        finally:
            client.delete(f"/api/playlists/{playlist_id}")
