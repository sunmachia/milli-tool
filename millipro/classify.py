"""各動画に歌唱コンテンツが含まれるかをGeminiで判定し、SQLiteに保存する。"""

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

CONTENT_TYPES = (
    "karaoke_stream",
    "cover",
    "medley",
    "original_song",
    "singing_short",
    "other_singing",
    "none",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS video_classifications (
    video_id TEXT PRIMARY KEY,
    is_singing INTEGER NOT NULL,
    content_type TEXT NOT NULL,
    confidence REAL NOT NULL,
    reason TEXT,
    model TEXT,
    classified_at TEXT NOT NULL
);
"""


class Judgment(BaseModel):
    video_id: str
    is_singing: bool
    content_type: Literal[
        "karaoke_stream",
        "cover",
        "medley",
        "original_song",
        "singing_short",
        "other_singing",
        "none",
    ]
    confidence: float
    reason: str


class BatchJudgment(BaseModel):
    results: list[Judgment]


PROMPT_HEADER = """あなたはVTuberのYouTube動画を分類するアシスタントです。
各動画に「歌唱コンテンツ」が含まれるかを判定してください。

content_type の定義:
- karaoke_stream: 歌枠・歌唱配信
- cover: 歌ってみた・カバー動画
- medley: 歌唱メドレー
- original_song: オリジナル曲の歌唱・MV
- singing_short: 歌唱系ショート
- other_singing: 上記以外で歌唱を含む（記念配信での歌唱等）
- none: 歌唱なし

判定ルール:
- タイトル・概要欄・上位コメントを根拠にする。
- タイトルに「歌枠」「cover」等がなくても、セトリや歌唱タイムスタンプが確認できれば歌唱あり。
- ゲーム実況のチャプター、BGM、鼻歌、歌枠の告知だけ、カラオケの話題だけは歌唱に含めない。
- 判断に迷う場合は is_singing=false とし、confidence を0.5未満にして reason に「要確認」と書く。
- 入力された全動画について、同じ video_id で必ず1件ずつ返す。

入力:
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


def load_targets(conn, refresh, limit):
    sql = """
        SELECT v.video_id, v.title, v.description
        FROM videos v
    """
    params = []
    if not refresh:
        sql += " LEFT JOIN video_classifications c ON c.video_id = v.video_id WHERE c.video_id IS NULL"
    sql += " ORDER BY v.published_at DESC"
    if limit:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


def build_prompt(conn, batch):
    blocks = []
    for i, (video_id, title, description) in enumerate(batch, 1):
        comments = [
            row[0]
            for row in conn.execute(
                "SELECT text FROM comments WHERE video_id = ? ORDER BY rank LIMIT 3",
                (video_id,),
            )
        ]
        comment_text = "\n".join(f"- {shorten(c, 300)}" for c in comments) or "- (なし)"
        blocks.append(
            f"[{i}] video_id: {video_id}\n"
            f"title: {title}\n"
            f"description: {shorten(description, 500)}\n"
            f"comments:\n{comment_text}"
        )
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
                    response_schema=BatchJudgment,
                    temperature=0.1,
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
            print(f"  [retry] {wait}秒待機して再試行します... ({message[:60]})")
            time.sleep(wait)
    raise RuntimeError("APIエラーが継続しました")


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
        results = json.loads(response.text).get("results", [])
        return batch_no, batch, results, None
    except RateLimitExhausted as e:
        return batch_no, batch, None, ("stop", str(e))
    except Exception as e:
        return batch_no, batch, None, ("error", str(e)[:150])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--workers", type=int, default=3, help="並列リクエスト数")
    parser.add_argument("--rpm", type=int, default=10, help="1分あたりのAPIリクエスト上限")
    parser.add_argument("--limit", type=int, default=None, help="テスト用: 処理する動画数の上限")
    parser.add_argument("--refresh", action="store_true", help="分類済み動画も再判定する")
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

    singing = 0
    none = 0
    missing = 0

    executor = ThreadPoolExecutor(max_workers=args.workers)
    futures = [executor.submit(process_batch, job, api_key, args.model) for job in jobs]
    try:
        for fut in as_completed(futures):
            batch_no, batch, results, err = fut.result()
            if err:
                if err[0] == "stop":
                    print(f"[STOP] {err[1]} 残りは次回実行時に処理されます。")
                    for f in futures:
                        f.cancel()
                    break
                print(f"[ERROR] batch {batch_no}: {err[1]}")
                continue

            batch_ids = {row[0] for row in batch}
            returned = set()
            for r in results:
                video_id = r.get("video_id")
                if video_id not in batch_ids:
                    continue
                returned.add(video_id)
                content_type = r.get("content_type")
                if content_type not in CONTENT_TYPES:
                    content_type = "none"
                is_singing = int(bool(r.get("is_singing")))
                confidence = max(0.0, min(1.0, float(r.get("confidence", 0))))
                conn.execute(
                    """INSERT INTO video_classifications
                       (video_id, is_singing, content_type, confidence, reason, model, classified_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(video_id) DO UPDATE SET
                         is_singing = excluded.is_singing,
                         content_type = excluded.content_type,
                         confidence = excluded.confidence,
                         reason = excluded.reason,
                         model = excluded.model,
                         classified_at = excluded.classified_at""",
                    (
                        video_id,
                        is_singing,
                        content_type,
                        confidence,
                        r.get("reason", ""),
                        args.model,
                        now_iso(),
                    ),
                )
                singing += is_singing
                none += 1 - is_singing

            missing += len(batch_ids - returned)
            conn.commit()
            print(
                f"[{batch_no}/{len(batches)}] {len(batch)}本 -> "
                f"歌唱{sum(1 for r in results if r.get('is_singing'))} / 返却{len(returned)}"
            )
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
        conn.close()

    print(f"完了: 歌唱あり{singing}本 / 歌唱なし{none}本 / 未返却{missing}本")


if __name__ == "__main__":
    main()
