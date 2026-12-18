"""歌唱動画から、実際に歌われた曲をGeminiで抽出してSQLiteに保存する。"""

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Literal

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "milli.db")
DEFAULT_MODEL = "gemini-3.5-flash-lite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS song_mentions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT NOT NULL,
    title TEXT NOT NULL,
    artist TEXT,
    timestamp_sec INTEGER,
    source TEXT,
    evidence TEXT,
    confidence REAL,
    model TEXT,
    extracted_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_song_mentions_video ON song_mentions(video_id);
CREATE INDEX IF NOT EXISTS idx_song_mentions_title ON song_mentions(title);

CREATE TABLE IF NOT EXISTS song_extractions (
    video_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    song_count INTEGER NOT NULL,
    error TEXT,
    raw_json TEXT,
    extracted_at TEXT NOT NULL
);
"""


class Song(BaseModel):
    video_id: str
    title: str
    artist: str | None
    timestamp_sec: int | None
    source: Literal["title", "description", "pinned_comment", "channel_comment", "comment", "unknown"]
    evidence: str
    confidence: float


class SongList(BaseModel):
    songs: list[Song]


PROMPT_HEADER = """あなたはVTuberの歌唱動画からセットリストを抽出するアシスタントです。
以下には複数の動画情報が含まれています。各動画で実際に歌唱された曲だけを抽出してください。

ルール:
- セトリ（概要欄・固定コメント・タイムスタンプ付きコメント）を優先の根拠にする。
- タイトルに曲名が書かれている場合（例: 「【スピカ】… #歌ってみた」「曲名 / 名前 (cover)」「『晴る』歌ってみた」）は、概要欄やコメントにセトリがなくても、その曲を必ず抽出する（source は "title"、confidence 0.8以上）。
- 視聴者のリクエスト、歌詞の引用、BGM、曲についての雑談だけ、配信スケジュールの時刻は除外する。
- 同じ曲が複数のコメントに書かれている場合は、同じ動画内に限って1件へ統合し、最も信頼できるタイムスタンプを採用する。
- video_id が異なる動画は、曲名が同じでも絶対に統合しない。入力されたすべての動画を個別に処理し、入力にない video_id は使わない。
- 曲名は書かれている表記のまま出力する。アーティストが不明なら null。
- 根拠が弱い場合は confidence を下げる（0.5未満）。
- 曲が1曲もない動画は出力に含めなくてよい（例: クイズ・雑談・ダンスのみ）。

動画情報:
"""


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def init_db(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def shorten(text, limit):
    text = " ".join((text or "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


def format_seconds(sec):
    if sec is None:
        return "?"
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def load_targets(conn, refresh, limit):
    sql = """
        SELECT v.video_id, v.title, v.description
        FROM videos v
        JOIN video_classifications c ON c.video_id = v.video_id AND c.is_singing = 1
    """
    params = []
    if not refresh:
        sql += (
            " LEFT JOIN song_extractions e ON e.video_id = v.video_id"
            " WHERE e.video_id IS NULL OR e.status = 'error'"
        )
    sql += " ORDER BY v.published_at"
    if limit:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


def build_video_block(conn, video_id, title, description):
    comments = []
    seen = set()
    rows = conn.execute(
        """SELECT comment_id, rank, author_name, is_channel_owner, like_count, text
           FROM comments WHERE video_id = ? AND rank < 5 ORDER BY rank""",
        (video_id,),
    ).fetchall()
    rows += conn.execute(
        """SELECT comment_id, rank, author_name, is_channel_owner, like_count, text
           FROM comments WHERE video_id = ? AND text LIKE '%:%'
           ORDER BY like_count DESC LIMIT 10""",
        (video_id,),
    ).fetchall()
    for comment_id, rank, author, is_owner, likes, text in rows:
        if comment_id in seen:
            continue
        seen.add(comment_id)
        label = "投稿者" if is_owner else (author or "視聴者")
        comments.append(f"- [rank {rank}, {likes}いいね, {label}] {shorten(text, 1200)}")

    ts_rows = conn.execute(
        """SELECT seconds, line FROM timestamps
           WHERE video_id = ? ORDER BY seconds LIMIT 80""",
        (video_id,),
    ).fetchall()
    ts_text = "\n".join(f"- {format_seconds(sec)} {shorten(line, 100)}" for sec, line in ts_rows)

    return (
        f"=== video_id: {video_id} ===\n"
        f"title: {title}\n"
        f"description:\n{shorten(description, 2000)}\n"
        "comments:\n"
        + ("\n".join(comments) or "- (なし)")
        + "\n"
        "timestamps:\n"
        + (ts_text or "- (なし)")
    )


def build_prompt(conn, batch):
    blocks = [build_video_block(conn, vid, title, desc) for vid, title, desc in batch]
    return PROMPT_HEADER + "\n\n".join(blocks)


class RateLimitExhausted(Exception):
    pass


def generate_with_retry(client, model, prompt, max_retries=5):
    for attempt in range(max_retries):
        acquire_slot()
        try:
            return client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=SongList,
                    temperature=0.1,
                    max_output_tokens=16384,
                ),
            )
        except Exception as e:
            message = str(e)
            is_rate_limit = "429" in message or "RESOURCE_EXHAUSTED" in message
            is_transient = any(
                key in message for key in ("503", "UNAVAILABLE", "500", "INTERNAL")
            )
            if not (is_rate_limit or is_transient):
                raise
            if attempt == max_retries - 1:
                if is_rate_limit:
                    raise RateLimitExhausted("Gemini APIのレート制限に達しました。")
                raise
            wait = min(30, 3 * (2**attempt))
            print(f"  [retry] {wait}秒待機... ({message[:60]})")
            time.sleep(wait)
    raise RuntimeError("APIエラーが継続しました")


def save_extraction(conn, video_id, songs, status, error=None, model=DEFAULT_MODEL):
    conn.execute("DELETE FROM song_mentions WHERE video_id = ?", (video_id,))
    for s in songs:
        conn.execute(
            """INSERT INTO song_mentions
               (video_id, title, artist, timestamp_sec, source, evidence,
                confidence, model, extracted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                video_id,
                (s.get("title") or "").strip(),
                (s.get("artist") or None),
                s.get("timestamp_sec"),
                s.get("source", "unknown"),
                (s.get("evidence") or "")[:300],
                max(0.0, min(1.0, float(s.get("confidence", 0)))),
                model,
                now_iso(),
            ),
        )
    conn.execute(
        """INSERT INTO song_extractions
           (video_id, status, song_count, error, raw_json, extracted_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(video_id) DO UPDATE SET
             status = excluded.status,
             song_count = excluded.song_count,
             error = excluded.error,
             raw_json = excluded.raw_json,
             extracted_at = excluded.extracted_at""",
        (
            video_id,
            status,
            len(songs),
            error,
            json.dumps(songs, ensure_ascii=False),
            now_iso(),
        ),
    )


_thread_local = threading.local()
_rate_lock = threading.Lock()
_rate_state = {"interval": 6.0, "last": 0.0}


def set_rpm(rpm):
    _rate_state["interval"] = 60.0 / max(1, rpm)


def acquire_slot():
    with _rate_lock:
        now = time.monotonic()
        wait = _rate_state["last"] + _rate_state["interval"] - now
        if wait > 0:
            time.sleep(wait)
        _rate_state["last"] = time.monotonic()


def get_client(api_key):
    client = getattr(_thread_local, "client", None)
    if client is None:
        client = genai.Client(api_key=api_key)
        _thread_local.client = client
    return client


def process_batch(job, api_key, model):
    batch_no, batch, prompt = job
    client = get_client(api_key)
    try:
        response = generate_with_retry(client, model, prompt)
        songs = json.loads(response.text).get("songs", [])
        return batch_no, batch, songs, None
    except RateLimitExhausted as e:
        return batch_no, batch, None, ("stop", str(e))
    except Exception as e:
        return batch_no, batch, None, ("error", str(e)[:300])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--workers", type=int, default=2, help="並列リクエスト数")
    parser.add_argument("--rpm", type=int, default=10, help="1分あたりのAPIリクエスト上限")
    parser.add_argument("--limit", type=int, default=None, help="テスト用: 処理する動画数の上限")
    parser.add_argument("--refresh", action="store_true", help="抽出済み動画も再抽出する")
    args = parser.parse_args()

    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        sys.exit("GEMINI_API_KEY が設定されていません。.env を確認してください。")

    set_rpm(args.rpm)
    conn = init_db(args.db)
    targets = load_targets(conn, args.refresh, args.limit)
    batches = [targets[i : i + args.batch_size] for i in range(0, len(targets), args.batch_size)]
    jobs = [(no, batch, build_prompt(conn, batch)) for no, batch in enumerate(batches, 1)]
    total_songs = 0
    errors = 0

    executor = ThreadPoolExecutor(max_workers=args.workers)
    futures = [executor.submit(process_batch, job, api_key, args.model) for job in jobs]
    try:
        for fut in as_completed(futures):
            batch_no, batch, songs, err = fut.result()
            if err:
                if err[0] == "stop":
                    print(f"[STOP] {err[1]} 残りは次回実行時に処理されます。")
                    for f in futures:
                        f.cancel()
                    break
                for video_id, title, _ in batch:
                    save_extraction(conn, video_id, [], "error", err[1], args.model)
                conn.commit()
                errors += len(batch)
                print(f"[ERROR] batch {batch_no}: {err[1][:120]}")
                continue

            batch_ids = {row[0] for row in batch}
            by_video = {}
            for s in songs:
                vid = s.get("video_id")
                if vid in batch_ids:
                    by_video.setdefault(vid, []).append(s)

            batch_song_count = 0
            for video_id, title, _ in batch:
                songs_for_video = by_video.get(video_id, [])
                save_extraction(conn, video_id, songs_for_video, "ok", model=args.model)
                batch_song_count += len(songs_for_video)
            conn.commit()
            total_songs += batch_song_count
            print(
                f"[{batch_no}/{len(batches)}] {len(batch)}本 -> {batch_song_count}曲 "
                f"({batch[0][1][:22]} 他)"
            )
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
        conn.close()

    print(
        f"完了: 動画{len(targets)}本({len(batches)}バッチ) / 曲{total_songs}件 / エラー{errors}本"
    )


if __name__ == "__main__":
    main()
