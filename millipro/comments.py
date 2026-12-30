"""動画のコメントを取得し、セトリ用のタイムスタンプを抽出してSQLiteに保存する。"""

import argparse
import json
import os
import re
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "milli.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS comments (
    comment_id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL,
    author_name TEXT,
    author_channel_id TEXT,
    text TEXT NOT NULL,
    like_count INTEGER DEFAULT 0,
    published_at TEXT,
    updated_at TEXT,
    rank INTEGER,
    is_pinned_guess INTEGER DEFAULT 0,
    is_channel_owner INTEGER DEFAULT 0,
    collected_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_comments_video ON comments(video_id);

CREATE TABLE IF NOT EXISTS timestamps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT NOT NULL,
    comment_id TEXT,
    source TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    line TEXT NOT NULL,
    song_text TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    UNIQUE (video_id, source, seconds, song_text)
);

CREATE INDEX IF NOT EXISTS idx_timestamps_video ON timestamps(video_id);

CREATE TABLE IF NOT EXISTS comment_fetches (
    video_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    comment_count INTEGER NOT NULL,
    timestamp_count INTEGER NOT NULL,
    error TEXT,
    fetched_at TEXT NOT NULL
);
"""

# 「12:34 曲名」「1:23:45 曲名 / アーティスト」等を拾う
TIMESTAMP_LINE_RE = re.compile(
    r"^\s*(?:[\[\(#▶▷◆■●・*※]\s*)*"
    r"(?:(?P<h>\d{1,2}):)?(?P<m>\d{1,2}):(?P<s>\d{2})"
    r"\s*(?:[\]\)]\s*)?"
    r"(?:[-–—:：|｜]\s*)?"
    r"(?P<text>\S.*)$"
)

# 時刻・配信開始などを曲名と誤認しないための最低限のフィルタ
NON_SONG_PREFIXES = ("から", "まで", "開始", "終了", "スタート", "配信", "時点", "現在", "頃", "ごろ", "以降", "以前")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def init_db(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def extract_timestamps(text):
    """テキストから (秒, 行, 曲名候補) のリストを返す。"""
    entries = []
    for line in (text or "").splitlines():
        m = TIMESTAMP_LINE_RE.match(line)
        if not m:
            continue
        hours = int(m.group("h") or 0)
        minutes = int(m.group("m"))
        seconds = int(m.group("s"))
        if minutes > 59 or seconds > 59:
            continue
        song_text = m.group("text").strip()
        if len(song_text) < 2 or song_text.startswith(NON_SONG_PREFIXES):
            continue
        entries.append((hours * 3600 + minutes * 60 + seconds, line.strip(), song_text))
    return entries


def get_error_reason(e):
    try:
        data = json.loads(e.content.decode("utf-8"))
        return data["error"]["errors"][0].get("reason", "")
    except Exception:
        return ""


def fetch_comments(youtube, video_id, max_comments):
    comments = []
    page_token = None
    while len(comments) < max_comments:
        resp = youtube.commentThreads().list(
            part="snippet",
            videoId=video_id,
            order="relevance",
            maxResults=min(100, max_comments - len(comments)),
            textFormat="plainText",
            pageToken=page_token,
        ).execute()
        items = resp.get("items", [])
        if not items:
            break
        for item in items:
            top = item["snippet"]["topLevelComment"]
            s = top["snippet"]
            comments.append(
                {
                    "comment_id": top["id"],
                    "author_name": s.get("authorDisplayName"),
                    "author_channel_id": (s.get("authorChannelId") or {}).get("value"),
                    "text": s.get("textOriginal") or s.get("textDisplay", ""),
                    "like_count": s.get("likeCount", 0),
                    "published_at": s.get("publishedAt"),
                    "updated_at": s.get("updatedAt"),
                }
            )
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return comments[:max_comments]


_thread_local = threading.local()


def get_youtube(api_key):
    youtube = getattr(_thread_local, "youtube", None)
    if youtube is None:
        youtube = build("youtube", "v3", developerKey=api_key)
        _thread_local.youtube = youtube
    return youtube


def process_video(target, api_key, max_comments):
    video_id, channel_id, title, description = target
    youtube = get_youtube(api_key)
    status, error, comments = "ok", None, []
    for attempt in range(3):
        try:
            comments = fetch_comments(youtube, video_id, max_comments)
            break
        except HttpError as e:
            reason = get_error_reason(e)
            if reason == "commentsDisabled":
                status, comments = "disabled", []
                break
            if reason == "quotaExceeded":
                status, error = "quota", "quotaExceeded"
                break
            status = "error"
            error = f"HTTP {e.resp.status} {reason}".strip()
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            break
    return {
        "video_id": video_id,
        "channel_id": channel_id,
        "title": title,
        "description": description,
        "status": status,
        "error": error,
        "comments": comments,
    }


def load_targets(conn, refresh, limit, video_ids=None):
    sql = """
        SELECT v.video_id, v.channel_id, v.title, v.description
        FROM videos v
    """
    params = []
    where = []
    if not refresh:
        sql += " LEFT JOIN comment_fetches f ON f.video_id = v.video_id"
        where.append("(f.video_id IS NULL OR f.status = 'error')")
    if video_ids:
        where.append("v.video_id IN (%s)" % ",".join("?" * len(video_ids)))
        params.extend(video_ids)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY v.published_at DESC"
    if limit:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--max-comments", type=int, default=100)
    parser.add_argument("--limit", type=int, default=None, help="テスト用: 処理する動画数の上限")
    parser.add_argument("--refresh", action="store_true", help="取得済み動画も再取得する")
    parser.add_argument("--video", action="append", help="対象video_idを限定（複数指定可）")
    parser.add_argument("--workers", type=int, default=8, help="並列取得のワーカー数")
    args = parser.parse_args()

    load_dotenv()
    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        sys.exit("YOUTUBE_API_KEY が設定されていません。.env を確認してください。")

    conn = init_db(args.db)
    targets = load_targets(conn, args.refresh, args.limit, args.video)

    total_comments = 0
    total_ts = 0
    disabled = 0
    errors = 0

    executor = ThreadPoolExecutor(max_workers=args.workers)
    futures = [
        executor.submit(process_video, target, api_key, args.max_comments)
        for target in targets
    ]
    try:
        for i, fut in enumerate(as_completed(futures), 1):
            res = fut.result()
            video_id = res["video_id"]
            channel_id = res["channel_id"]
            title = res["title"]
            description = res["description"]
            status = res["status"]
            error = res["error"]
            comments = res["comments"]

            if status == "quota":
                print("[STOP] APIクォータ上限に達しました。日を改めて再実行してください。")
                for f in futures:
                    f.cancel()
                break
            if status == "disabled":
                disabled += 1
            elif status == "error":
                errors += 1

            ts_count = 0
            for rank, c in enumerate(comments):
                conn.execute(
                    """INSERT OR IGNORE INTO comments
                       (comment_id, video_id, author_name, author_channel_id, text,
                        like_count, published_at, updated_at, rank,
                        is_pinned_guess, is_channel_owner, collected_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        c["comment_id"],
                        video_id,
                        c["author_name"],
                        c["author_channel_id"],
                        c["text"],
                        c["like_count"],
                        c["published_at"],
                        c["updated_at"],
                        rank,
                        int(rank == 0),
                        int(c["author_channel_id"] == channel_id),
                        now_iso(),
                    ),
                )
                for seconds, line, song_text in extract_timestamps(c["text"]):
                    cur = conn.execute(
                        """INSERT OR IGNORE INTO timestamps
                           (video_id, comment_id, source, seconds, line, song_text, collected_at)
                           VALUES (?, ?, 'comment', ?, ?, ?, ?)""",
                        (video_id, c["comment_id"], seconds, line, song_text, now_iso()),
                    )
                    ts_count += cur.rowcount

            for seconds, line, song_text in extract_timestamps(description):
                cur = conn.execute(
                    """INSERT OR IGNORE INTO timestamps
                       (video_id, comment_id, source, seconds, line, song_text, collected_at)
                       VALUES (?, NULL, 'description', ?, ?, ?, ?)""",
                    (video_id, seconds, line, song_text, now_iso()),
                )
                ts_count += cur.rowcount

            conn.execute(
                """INSERT INTO comment_fetches
                   (video_id, status, comment_count, timestamp_count, error, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(video_id) DO UPDATE SET
                     status = excluded.status,
                     comment_count = excluded.comment_count,
                     timestamp_count = excluded.timestamp_count,
                     error = excluded.error,
                     fetched_at = excluded.fetched_at""",
                (video_id, status, len(comments), ts_count, error, now_iso()),
            )
            conn.commit()

            total_comments += len(comments)
            total_ts += ts_count
            print(f"[{i}/{len(targets)}] {title[:34]} comments={len(comments)} ts={ts_count} {status}")
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
        conn.close()

    print(
        f"完了: 動画{len(targets)}本 / コメント{total_comments}件 / "
        f"タイムスタンプ{total_ts}件 / コメント不可{disabled}本 / エラー{errors}本"
    )


if __name__ == "__main__":
    main()
