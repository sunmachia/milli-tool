"""ミリプロ関連チャンネルの2026年動画メタデータを収集し、SQLiteに保存する。"""

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CHANNELS = os.path.join(BASE_DIR, "channels.json")
DEFAULT_DB = os.path.join(BASE_DIR, "data", "milli.db")
DEFAULT_START = "2026-01-01T00:00:00Z"

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    channel_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT,
    uploads_playlist_id TEXT,
    collected_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS videos (
    video_id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL REFERENCES channels(channel_id),
    title TEXT NOT NULL,
    description TEXT,
    published_at TEXT NOT NULL,
    live_broadcast_content TEXT,
    collected_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_videos_channel ON videos(channel_id);
CREATE INDEX IF NOT EXISTS idx_videos_published ON videos(published_at);
"""


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_channels(path):
    with open(path, encoding="utf-8") as f:
        channels = json.load(f).get("channels", [])
    if not channels:
        sys.exit(f"チャンネル定義が空です: {path}")
    return channels


def init_db(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def resolve_uploads_playlist(youtube, channel):
    """チャンネルIDから uploads プレイリストIDとAPI上のチャンネル名を取得する。"""
    resp = youtube.channels().list(
        part="snippet,contentDetails",
        id=channel["channel_id"],
    ).execute()
    items = resp.get("items", [])
    if not items:
        raise RuntimeError(f"チャンネルが見つかりません: {channel['channel_id']}")
    item = items[0]
    uploads_id = item["contentDetails"]["relatedPlaylists"]["uploads"]
    return uploads_id, item["snippet"]["title"]


def collect_channel(youtube, conn, channel, start, max_pages=None):
    uploads_id, api_title = resolve_uploads_playlist(youtube, channel)
    conn.execute(
        """INSERT INTO channels (channel_id, name, kind, uploads_playlist_id, collected_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(channel_id) DO UPDATE SET
             name = excluded.name,
             kind = excluded.kind,
             uploads_playlist_id = excluded.uploads_playlist_id,
             collected_at = excluded.collected_at""",
        (channel["channel_id"], channel["name"], channel.get("kind"), uploads_id, now_iso()),
    )

    page_token = None
    pages = 0
    in_range = 0
    new_count = 0
    updated_count = 0
    oldest = None

    while True:
        resp = youtube.playlistItems().list(
            part="snippet,contentDetails",
            playlistId=uploads_id,
            maxResults=50,
            pageToken=page_token,
        ).execute()
        pages += 1
        reached_old = False

        for item in resp.get("items", []):
            snippet = item["snippet"]
            published = item["contentDetails"].get("videoPublishedAt", snippet["publishedAt"])
            if published < start:
                reached_old = True
                continue

            video_id = item["contentDetails"]["videoId"]
            in_range += 1
            if oldest is None or published < oldest:
                oldest = published

            values = (
                video_id,
                channel["channel_id"],
                snippet.get("title", ""),
                snippet.get("description", ""),
                published,
                snippet.get("liveBroadcastContent"),
                now_iso(),
            )
            cur = conn.execute(
                """INSERT OR IGNORE INTO videos
                   (video_id, channel_id, title, description, published_at,
                    live_broadcast_content, collected_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                values,
            )
            if cur.rowcount:
                new_count += 1
            else:
                # 予約投稿のタイトル変更や配信後の概要欄更新を既存行にも反映する。
                updated = conn.execute(
                    """UPDATE videos
                       SET channel_id = ?, title = ?, description = ?, published_at = ?,
                           live_broadcast_content = ?, collected_at = ?
                       WHERE video_id = ?
                         AND (channel_id IS NOT ? OR title IS NOT ? OR description IS NOT ?
                              OR published_at IS NOT ? OR live_broadcast_content IS NOT ?)""",
                    (
                        values[1],
                        values[2],
                        values[3],
                        values[4],
                        values[5],
                        values[6],
                        video_id,
                        values[1],
                        values[2],
                        values[3],
                        values[4],
                        values[5],
                    ),
                )
                updated_count += updated.rowcount

        conn.commit()
        page_token = resp.get("nextPageToken")
        if reached_old or not page_token:
            break
        if max_pages and pages >= max_pages:
            break
        time.sleep(0.2)  # 無料枠に優しく

    return {
        "name": channel["name"],
        "api_title": api_title,
        "pages": pages,
        "in_range": in_range,
        "new": new_count,
        "updated": updated_count,
        "oldest": oldest,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channels", default=DEFAULT_CHANNELS)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--max-pages", type=int, default=None, help="テスト用: 1チャンネルあたりの最大ページ数")
    args = parser.parse_args()

    load_dotenv()
    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        sys.exit("YOUTUBE_API_KEY が設定されていません。.env を確認してください。")

    youtube = build("youtube", "v3", developerKey=api_key)
    conn = init_db(args.db)
    channels = load_channels(args.channels)

    total_new = 0
    total_updated = 0
    try:
        for channel in channels:
            try:
                result = collect_channel(youtube, conn, channel, args.start, args.max_pages)
            except (HttpError, RuntimeError) as e:
                print(f"[ERROR] {channel['name']}: {e}")
                continue
            total_new += result["new"]
            total_updated += result["updated"]
            print(
                f"[OK] {result['name']} ({result['api_title']}): "
                f"{result['pages']}ページ / 対象{result['in_range']}本 / 新規{result['new']}本"
                f" / 更新{result['updated']}本 / 最古 {result['oldest']}"
            )
    finally:
        conn.close()

    print(f"完了: 新規 {total_new} 本 / メタデータ更新 {total_updated} 本を {args.db} に保存しました。")


if __name__ == "__main__":
    main()
