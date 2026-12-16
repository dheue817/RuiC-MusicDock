"""本地曲库：下载记录与设置，SQLite 持久化。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import DB_PATH, MUSIC_DIR
from .models import Track

_SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    artists TEXT NOT NULL,
    album TEXT,
    quality TEXT,
    ext TEXT,
    path TEXT NOT NULL UNIQUE,
    size INTEGER DEFAULT 0,
    duration INTEGER DEFAULT 0,
    cover_url TEXT,
    provider TEXT,
    lyrics INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_downloads_created ON downloads(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_downloads_uid ON downloads(uid);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS favorites (
    uid TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    artists TEXT NOT NULL,
    album TEXT DEFAULT '',
    duration INTEGER DEFAULT 0,
    cover_url TEXT DEFAULT '',
    qualities TEXT DEFAULT '[]',
    extra TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_favorites_created ON favorites(created_at DESC);
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    cover_url TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS playlist_tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playlist_id INTEGER NOT NULL,
    uid TEXT NOT NULL,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    artists TEXT NOT NULL,
    album TEXT DEFAULT '',
    duration INTEGER DEFAULT 0,
    cover_url TEXT DEFAULT '',
    qualities TEXT DEFAULT '[]',
    extra TEXT DEFAULT '{}',
    position INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(playlist_id, uid),
    FOREIGN KEY(playlist_id) REFERENCES playlists(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_playlist_tracks_pid ON playlist_tracks(playlist_id, position ASC, id ASC);
"""

_DEFAULT_SETTINGS = {
    "save_dir": str(MUSIC_DIR),
    "concurrency": "2",
    "mirror_enabled": "1",
    "quality_pref": "lossless",
}


class Library:
    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def init(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            for key, value in _DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)",
                    (key, value),
                )
            conn.commit()

    def add(
        self,
        *,
        uid: str,
        source: str,
        source_id: str,
        title: str,
        artists: list[str],
        album: str,
        quality: str,
        ext: str,
        path: Path,
        size: int,
        duration: int,
        cover_url: str,
        provider: str,
        lyrics: bool,
    ) -> dict[str, Any]:
        created_at = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO downloads
                (uid, source, source_id, title, artists, album, quality, ext,
                 path, size, duration, cover_url, provider, lyrics, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    source,
                    source_id,
                    title,
                    json.dumps(artists, ensure_ascii=False),
                    album,
                    quality,
                    ext,
                    str(path),
                    int(size),
                    int(duration),
                    cover_url,
                    provider,
                    1 if lyrics else 0,
                    created_at,
                ),
            )
            conn.commit()
            item_id = int(cursor.lastrowid)
        return self.get(item_id) or {}

    def get(self, item_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM downloads WHERE id = ?", (item_id,)).fetchone()
        return self._row(row)

    def list(self, limit: int = 200, query: str = "") -> list[dict[str, Any]]:
        sql = "SELECT * FROM downloads"
        params: list[Any] = []
        if query:
            sql += " WHERE title LIKE ? OR artists LIKE ? OR album LIKE ?"
            like = f"%{query}%"
            params.extend([like, like, like])
        sql += " ORDER BY datetime(created_at) DESC, id DESC LIMIT ?"
        params.append(max(1, min(limit, 1000)))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row) for row in rows if row]

    def delete(self, item_id: int) -> dict[str, Any] | None:
        item = self.get(item_id)
        if not item:
            return None
        with self._connect() as conn:
            conn.execute("DELETE FROM downloads WHERE id = ?", (item_id,))
            conn.commit()
        return item

    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS count, COALESCE(SUM(size), 0) AS size FROM downloads"
            ).fetchone()
        return {"count": int(row["count"]), "size": int(row["size"])}

    def settings(self) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        values = dict(_DEFAULT_SETTINGS)
        values.update({row["key"]: row["value"] for row in rows})
        return values

    def save_settings(self, updates: dict[str, str]) -> dict[str, str]:
        allowed = set(_DEFAULT_SETTINGS)
        with self._connect() as conn:
            for key, value in updates.items():
                if key not in allowed:
                    continue
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str(value)),
                )
            conn.commit()
        return self.settings()

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        try:
            item["artists"] = json.loads(item.get("artists") or "[]")
        except json.JSONDecodeError:
            item["artists"] = [item.get("artists") or "未知艺术家"]
        item["artist_text"] = " / ".join(item["artists"])
        item["lyrics"] = bool(item.get("lyrics"))
        item["exists"] = Path(item["path"]).exists() if item.get("path") else False
        return item

    # ---------- 本地文件按 uid 匹配 ----------

    def find_download_by_uid(self, uid: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM downloads WHERE uid = ? ORDER BY datetime(created_at) DESC, id DESC",
                (uid,),
            ).fetchall()
        first_item = None
        for row in rows:
            item = self._row(row)
            if item:
                if first_item is None:
                    first_item = item
                if item.get("exists"):
                    return item
        return first_item

    def _local_download_map(self, uids: list[str]) -> dict[str, dict[str, Any]]:
        if not uids:
            return {}
        placeholders = ",".join("?" for _ in uids)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM downloads WHERE uid IN ({placeholders}) ORDER BY datetime(created_at) DESC, id DESC",
                uids,
            ).fetchall()
        mapped: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = self._row(row)
            if not item:
                continue
            uid = str(item["uid"])
            existing = mapped.get(uid)
            if existing is None or (not existing.get("exists") and item.get("exists")):
                mapped[uid] = item
        return mapped

    @staticmethod
    def _parse_track_row(row: sqlite3.Row) -> Track:
        raw = dict(row)
        try:
            artists = json.loads(raw.get("artists") or "[]")
        except json.JSONDecodeError:
            artists = [raw.get("artists") or "未知艺术家"]
        try:
            qualities = json.loads(raw.get("qualities") or "[]")
        except json.JSONDecodeError:
            qualities = []
        try:
            extra = json.loads(raw.get("extra") or "{}")
        except json.JSONDecodeError:
            extra = {}
        return Track(
            source=str(raw.get("source") or ""),
            source_id=str(raw.get("source_id") or ""),
            title=str(raw.get("title") or "未知曲目"),
            artists=list(artists) if isinstance(artists, list) else [str(artists)],
            album=str(raw.get("album") or ""),
            duration=int(raw.get("duration") or 0),
            cover_url=str(raw.get("cover_url") or ""),
            qualities=list(qualities) if isinstance(qualities, list) else [],
            extra=dict(extra) if isinstance(extra, dict) else {},
        )

    def _serialize_saved_track(
        self, row: sqlite3.Row, local_map: dict[str, dict[str, Any]]
    ) -> dict[str, Any]:
        track = self._parse_track_row(row)
        payload = track.to_dict()
        raw = dict(row)
        payload["created_at"] = raw.get("created_at") or ""
        if "position" in raw:
            payload["position"] = int(raw.get("position") or 0)
        local = local_map.get(track.uid)
        if local and local.get("exists"):
            payload["library_id"] = int(local["id"])
            payload["local_quality"] = local.get("quality") or ""
        else:
            payload["library_id"] = None
            payload["local_quality"] = ""
        return payload

    def find_track(self, uid: str) -> Track | None:
        """从收藏、歌单或本地曲库中按 uid 还原 Track（支持服务重启后直接试听/下载）。"""
        with self._connect() as conn:
            fav = conn.execute("SELECT * FROM favorites WHERE uid = ?", (uid,)).fetchone()
            if fav:
                return self._parse_track_row(fav)
            pl = conn.execute(
                "SELECT * FROM playlist_tracks WHERE uid = ? ORDER BY id DESC LIMIT 1",
                (uid,),
            ).fetchone()
            if pl:
                return self._parse_track_row(pl)
            dl = conn.execute(
                "SELECT * FROM downloads WHERE uid = ? ORDER BY id DESC LIMIT 1",
                (uid,),
            ).fetchone()
            if dl:
                item = self._row(dl)
                if item:
                    return Track(
                        source=str(item["source"]),
                        source_id=str(item["source_id"]),
                        title=str(item["title"]),
                        artists=list(item["artists"]),
                        album=str(item.get("album") or ""),
                        duration=int(item.get("duration") or 0),
                        cover_url=str(item.get("cover_url") or ""),
                        qualities=[str(item["quality"])] if item.get("quality") else [],
                    )
        return None

    # ---------- 我的收藏 ----------

    def add_favorite(self, track: Track) -> dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO favorites
                (uid, source, source_id, title, artists, album, duration, cover_url, qualities, extra, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(uid) DO UPDATE SET
                    title = excluded.title,
                    artists = excluded.artists,
                    album = excluded.album,
                    duration = CASE WHEN excluded.duration > 0 THEN excluded.duration ELSE favorites.duration END,
                    cover_url = CASE WHEN excluded.cover_url != '' THEN excluded.cover_url ELSE favorites.cover_url END,
                    qualities = excluded.qualities,
                    extra = CASE WHEN excluded.extra != '{}' THEN excluded.extra ELSE favorites.extra END
                """,
                (
                    track.uid,
                    track.source,
                    track.source_id,
                    track.title,
                    json.dumps(track.artists, ensure_ascii=False),
                    track.album,
                    int(track.duration or 0),
                    track.cover_url,
                    json.dumps(track.qualities, ensure_ascii=False),
                    json.dumps(track.extra or {}, ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM favorites WHERE uid = ?", (track.uid,)).fetchone()
        local_map = self._local_download_map([track.uid])
        return self._serialize_saved_track(row, local_map) if row else track.to_dict()

    def remove_favorite(self, uid: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM favorites WHERE uid = ?", (uid,))
            conn.commit()
            return cursor.rowcount > 0

    def list_favorites(self, query: str = "", limit: int = 500) -> list[dict[str, Any]]:
        sql = "SELECT * FROM favorites"
        params: list[Any] = []
        if query:
            sql += " WHERE title LIKE ? OR artists LIKE ? OR album LIKE ?"
            like = f"%{query}%"
            params.extend([like, like, like])
        sql += " ORDER BY datetime(created_at) DESC LIMIT ?"
        params.append(max(1, min(limit, 2000)))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        uids = [str(row["uid"]) for row in rows]
        local_map = self._local_download_map(uids)
        return [self._serialize_saved_track(row, local_map) for row in rows]

    def favorite_uids(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT uid FROM favorites ORDER BY datetime(created_at) DESC").fetchall()
        return [str(row["uid"]) for row in rows]

    # ---------- 播放列表（本地歌单） ----------

    def create_playlist(
        self, name: str, description: str = "", cover_url: str = ""
    ) -> dict[str, Any]:
        clean_name = (name or "").strip() or "未命名播放列表"
        clean_desc = (description or "").strip()
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO playlists (name, description, cover_url, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean_name, clean_desc, (cover_url or "").strip(), now, now),
            )
            conn.commit()
            pid = int(cursor.lastrowid)
        return self.get_playlist(pid, include_tracks=True) or {}

    def update_playlist(
        self,
        playlist_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        cover_url: str | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_playlist(playlist_id, include_tracks=False)
        if not existing:
            return None
        new_name = (name.strip() if name is not None else existing["name"]) or existing["name"]
        new_desc = description.strip() if description is not None else existing["description"]
        new_cover = cover_url.strip() if cover_url is not None else existing["cover_url"]
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE playlists
                SET name = ?, description = ?, cover_url = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_name, new_desc, new_cover, now, playlist_id),
            )
            conn.commit()
        return self.get_playlist(playlist_id, include_tracks=True)

    def delete_playlist(self, playlist_id: int) -> bool:
        with self._connect() as conn:
            conn.execute("DELETE FROM playlist_tracks WHERE playlist_id = ?", (playlist_id,))
            cursor = conn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
            conn.commit()
            return cursor.rowcount > 0

    def list_playlists(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    p.*,
                    COUNT(pt.id) AS track_count,
                    COALESCE(SUM(pt.duration), 0) AS total_duration,
                    (
                        SELECT pt2.cover_url
                        FROM playlist_tracks pt2
                        WHERE pt2.playlist_id = p.id AND pt2.cover_url != ''
                        ORDER BY pt2.position ASC, pt2.id ASC
                        LIMIT 1
                    ) AS first_cover
                FROM playlists p
                LEFT JOIN playlist_tracks pt ON pt.playlist_id = p.id
                GROUP BY p.id
                ORDER BY datetime(p.updated_at) DESC, p.id DESC
                """
            ).fetchall()
        playlists: list[dict[str, Any]] = []
        for row in rows:
            raw = dict(row)
            cover = raw.get("cover_url") or raw.get("first_cover") or ""
            playlists.append(
                {
                    "id": int(raw["id"]),
                    "name": str(raw["name"]),
                    "description": str(raw.get("description") or ""),
                    "cover_url": str(cover),
                    "track_count": int(raw.get("track_count") or 0),
                    "total_duration": int(raw.get("total_duration") or 0),
                    "created_at": str(raw.get("created_at") or ""),
                    "updated_at": str(raw.get("updated_at") or ""),
                }
            )
        return playlists

    def get_playlist(
        self, playlist_id: int, include_tracks: bool = True
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
            if not row:
                return None
            track_rows = conn.execute(
                """
                SELECT * FROM playlist_tracks
                WHERE playlist_id = ?
                ORDER BY position ASC, id ASC
                """,
                (playlist_id,),
            ).fetchall()
        raw = dict(row)
        uids = [str(r["uid"]) for r in track_rows]
        local_map = self._local_download_map(uids) if include_tracks else {}
        tracks = (
            [self._serialize_saved_track(r, local_map) for r in track_rows]
            if include_tracks
            else []
        )
        first_cover = next(
            (str(r["cover_url"]) for r in track_rows if r["cover_url"]), ""
        )
        total_duration = sum(int(r["duration"] or 0) for r in track_rows)
        result: dict[str, Any] = {
            "id": int(raw["id"]),
            "name": str(raw["name"]),
            "description": str(raw.get("description") or ""),
            "cover_url": str(raw.get("cover_url") or first_cover or ""),
            "track_count": len(track_rows),
            "total_duration": total_duration,
            "created_at": str(raw.get("created_at") or ""),
            "updated_at": str(raw.get("updated_at") or ""),
        }
        if include_tracks:
            result["tracks"] = tracks
        return result

    def add_tracks_to_playlist(
        self, playlist_id: int, tracks: list[Track]
    ) -> dict[str, Any] | None:
        if not self.get_playlist(playlist_id, include_tracks=False):
            return None
        now = datetime.now().isoformat(timespec="seconds")
        added = 0
        with self._connect() as conn:
            max_row = conn.execute(
                "SELECT COALESCE(MAX(position), 0) AS max_pos FROM playlist_tracks WHERE playlist_id = ?",
                (playlist_id,),
            ).fetchone()
            position = int(max_row["max_pos"] or 0)
            for track in tracks:
                exists = conn.execute(
                    "SELECT id FROM playlist_tracks WHERE playlist_id = ? AND uid = ?",
                    (playlist_id, track.uid),
                ).fetchone()
                if exists:
                    continue
                position += 1
                conn.execute(
                    """
                    INSERT INTO playlist_tracks
                    (playlist_id, uid, source, source_id, title, artists, album, duration,
                     cover_url, qualities, extra, position, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        playlist_id,
                        track.uid,
                        track.source,
                        track.source_id,
                        track.title,
                        json.dumps(track.artists, ensure_ascii=False),
                        track.album,
                        int(track.duration or 0),
                        track.cover_url,
                        json.dumps(track.qualities, ensure_ascii=False),
                        json.dumps(track.extra or {}, ensure_ascii=False),
                        position,
                        now,
                    ),
                )
                added += 1
            if added:
                conn.execute(
                    "UPDATE playlists SET updated_at = ? WHERE id = ?",
                    (now, playlist_id),
                )
            conn.commit()
        playlist = self.get_playlist(playlist_id, include_tracks=True)
        if playlist is not None:
            playlist["added_count"] = added
        return playlist

    def remove_track_from_playlist(self, playlist_id: int, uid: str) -> bool:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM playlist_tracks WHERE playlist_id = ? AND uid = ?",
                (playlist_id, uid),
            )
            if cursor.rowcount > 0:
                conn.execute(
                    "UPDATE playlists SET updated_at = ? WHERE id = ?",
                    (now, playlist_id),
                )
            conn.commit()
            return cursor.rowcount > 0
