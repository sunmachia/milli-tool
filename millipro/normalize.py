"""抽出された曲名・アーティストをGeminiで正規化し、楽曲マスタへ紐付ける。"""

import argparse
import json
import os
import sqlite3
import sys
import time
import unicodedata
from datetime import datetime, timezone

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "milli.db")
DEFAULT_MODEL = "gemini-3.1-flash-lite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS songs (
    song_id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_title TEXT NOT NULL,
    canonical_artist TEXT,
    is_vocaloid INTEGER NOT NULL DEFAULT 0,
    vocaloid_producer TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS song_aliases (
    raw_title TEXT NOT NULL,
    raw_artist TEXT NOT NULL,
    song_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (raw_title, raw_artist)
);
"""


class Alias(BaseModel):
    raw_title: str
    raw_artist: str | None


class CanonSong(BaseModel):
    canonical_title: str
    canonical_artist: str | None
    is_vocaloid: bool
    vocaloid_producer: str | None
    aliases: list[Alias]


class CanonBatch(BaseModel):
    songs: list[CanonSong]


PROMPT_HEADER = """あなたはJ-POP・ボカロ楽曲の名寄せを行うアシスタントです。
入力された (raw_title, raw_artist) のリストを同一楽曲ごとにグループ化し、正規化した曲名・アーティスト名を付けてください。

ルール:
- 表記揺れ（全角/半角、カタカナ/ひらがな、英語表記、副題の有無、feat.表記、括弧書きの別バージョン等）は同一楽曲として統合する。
- ただし明らかに別曲（例:「愛言葉」と「愛言葉IV」）は分ける。
- 既存の正規化済み曲に該当する場合は、その canonical_title / canonical_artist を再利用する。
- ボカロ曲（VOCALOID / SynthV / CeVIO 等のバーチャルシンガー楽曲）は is_vocaloid=true とし、vocaloid_producer に代表的なプロデューサー名を入れる。不明なら false / null。
- canonical_artist は原曲のアーティスト名。ボカロ曲はカバー歌唱者ではなく、原曲のプロデューサー名を入れる。不明なら null。
- aliases には入力された全 (raw_title, raw_artist) を漏れなく1回ずつ含める。

既存の正規化済み曲:
"""


INVALID_ARTISTS = {"", "不明", "unknown", "null", "none", "なし", "-", "n/a"}


def clean_artist(value):
    if value is None:
        return None
    text = str(value).strip().strip('"').strip("'")
    if text.casefold() in INVALID_ARTISTS:
        return None
    return text


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_key(title, artist=""):
    text = f"{title}\x1f{artist or ''}"
    return unicodedata.normalize("NFKC", text).strip().casefold()


def init_db(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    cols = [row[1] for row in conn.execute("PRAGMA table_info(song_mentions)")]
    if "song_id" not in cols:
        conn.execute("ALTER TABLE song_mentions ADD COLUMN song_id INTEGER")
    return conn


def load_existing_songs(conn):
    rows = conn.execute(
        """SELECT s.canonical_title, s.canonical_artist, s.is_vocaloid, s.vocaloid_producer
           FROM songs s
           LEFT JOIN song_mentions m ON m.song_id = s.song_id
           GROUP BY s.song_id
           ORDER BY COUNT(m.id) DESC
           LIMIT 300"""
    ).fetchall()
    lines = []
    for title, artist, is_voc, producer in rows:
        extra = f" / {artist or '不明'}"
        if is_voc:
            extra += f" [ボカロ, P:{producer or '不明'}]"
        lines.append(f"- {title}{extra}")
    return "\n".join(lines) or "- (なし)"


def build_prompt(existing_text, batch):
    lines = [f'- raw_title: "{t}" / raw_artist: "{(a or "").strip()}"' for t, a in batch]
    return PROMPT_HEADER + existing_text + "\n\n入力:\n" + "\n".join(lines)


class RateLimitExhausted(Exception):
    pass


def generate_with_retry(client, model, prompt, max_retries=5):
    for attempt in range(max_retries):
        try:
            return client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=CanonBatch,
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
            print(f"  [retry] {wait}秒待機... ({message[:60]})")
            time.sleep(wait)
    raise RuntimeError("APIエラーが継続しました")


def get_or_create_song(conn, title, artist, is_vocaloid, producer):
    row = conn.execute(
        """SELECT song_id FROM songs
           WHERE canonical_title = ? AND COALESCE(canonical_artist, '') = ?""",
        (title, artist or ""),
    ).fetchone()
    if row:
        return row[0]
    cur = conn.execute(
        """INSERT INTO songs (canonical_title, canonical_artist, is_vocaloid, vocaloid_producer, created_at)
           VALUES (?, ?, ?, ?, ?)""",
        (title, artist or None, int(is_vocaloid), producer or None, now_iso()),
    )
    return cur.lastrowid


def map_alias(conn, raw_title, raw_artist, song_id):
    conn.execute(
        """INSERT INTO song_aliases (raw_title, raw_artist, song_id, created_at)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(raw_title, raw_artist) DO UPDATE SET song_id = excluded.song_id""",
        (raw_title, raw_artist, song_id, now_iso()),
    )
    conn.execute(
        """UPDATE song_mentions SET song_id = ?
           WHERE title = ? AND COALESCE(artist, '') = ? AND song_id IS NULL""",
        (song_id, raw_title, raw_artist),
    )


VOICE_BANKS = {
    "可不", "初音ミク", "鏡音リン", "鏡音レン", "巡音ルカ", "meiko", "kaito",
    "gumi", "ia", "flower", "ずんだもん", "重音テト", "歌愛ユキ", "星界",
    "one", "裏命", "狐子", "羽累", "鳴花ヒメ", "鳴花ミコト", "v flower",
}


def title_key(title):
    text = unicodedata.normalize("NFKC", title).casefold()
    return "".join(ch for ch in text if not ch.isspace())


def artist_key(artist):
    return unicodedata.normalize("NFKC", artist or "").strip().casefold()


MANUAL_OVERRIDES = {
    # 誤判定・表記修正の手動上書き（曲名|正規化アーティスト）
    "プロポーズ|なとり": {"is_vocaloid": 0, "vocaloid_producer": None},
}


def cleanup_noise(conn):
    """曲名ではなく動画タイトル等を誤抽出したレコードを除去する。"""
    conn.execute(
        """DELETE FROM song_mentions
           WHERE title LIKE '%歌ってみた%' OR title LIKE '%歌枠%'
              OR title LIKE '%メドレー%' OR title LIKE '%shorts%'"""
    )
    conn.execute(
        """DELETE FROM songs WHERE song_id NOT IN (
               SELECT DISTINCT song_id FROM song_mentions WHERE song_id IS NOT NULL
           )"""
    )
    conn.execute(
        """DELETE FROM song_aliases WHERE song_id NOT IN (SELECT song_id FROM songs)"""
    )


def clean_and_fill_songs(conn):
    """不正なアーティスト表記を除去し、空欄はコメント由来の表記で補完する。"""
    for sid, artist, producer in conn.execute(
        "SELECT song_id, canonical_artist, vocaloid_producer FROM songs"
    ).fetchall():
        ca = clean_artist(artist)
        cp = clean_artist(producer)
        if ca != artist or cp != producer:
            conn.execute(
                "UPDATE songs SET canonical_artist = ?, vocaloid_producer = ? WHERE song_id = ?",
                (ca, cp, sid),
            )

    missing = conn.execute(
        "SELECT song_id FROM songs WHERE canonical_artist IS NULL OR TRIM(canonical_artist) = ''"
    ).fetchall()
    for (sid,) in missing:
        counts = {}
        for (raw_artist,) in conn.execute(
            "SELECT artist FROM song_mentions WHERE song_id = ? AND artist IS NOT NULL",
            (sid,),
        ):
            ca = clean_artist(raw_artist)
            if ca:
                counts[ca] = counts.get(ca, 0) + 1
        if counts:
            best = max(counts, key=counts.get)
            conn.execute(
                "UPDATE songs SET canonical_artist = ? WHERE song_id = ?", (best, sid)
            )


def apply_overrides(conn):
    for key, updates in MANUAL_OVERRIDES.items():
        title, artist = key.split("|", 1)
        sets = ", ".join(f"{col} = ?" for col in updates)
        values = list(updates.values()) + [title, artist]
        conn.execute(
            f"UPDATE songs SET {sets} WHERE canonical_title = ? AND COALESCE(canonical_artist, '') = ?",
            values,
        )


def merge_duplicate_songs(conn):
    """同じ曲名でアーティスト表記だけが違うレコードを統合する。"""
    rows = conn.execute(
        """SELECT s.song_id, s.canonical_title, s.canonical_artist,
                  s.is_vocaloid, s.vocaloid_producer,
                  (SELECT COUNT(*) FROM song_mentions m WHERE m.song_id = s.song_id) AS n
           FROM songs s"""
    ).fetchall()
    groups = {}
    for row in rows:
        groups.setdefault(title_key(row[1]), []).append(row)

    merged = 0
    for group in groups.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda r: (r[5], r[3], bool(r[2]), r[2] == r[4]), reverse=True)
        target = group[0]
        target_artist = artist_key(target[2])
        for other in group[1:]:
            other_artist = artist_key(other[2])
            compatible = (
                not target_artist
                or not other_artist
                or target_artist == other_artist
                or bool(target[3]) == bool(other[3])
                or target_artist in VOICE_BANKS
                or other_artist in VOICE_BANKS
            )
            if not compatible:
                continue
            conn.execute(
                "UPDATE song_mentions SET song_id = ? WHERE song_id = ?",
                (target[0], other[0]),
            )
            conn.execute(
                "UPDATE song_aliases SET song_id = ? WHERE song_id = ?",
                (target[0], other[0]),
            )
            conn.execute("DELETE FROM songs WHERE song_id = ?", (other[0],))
            merged += 1
            if not target[2] and other[2]:
                conn.execute(
                    "UPDATE songs SET canonical_artist = ? WHERE song_id = ?",
                    (other[2], target[0]),
                )
                target_artist = artist_key(other[2])
            if not target[4] and other[4]:
                conn.execute(
                    "UPDATE songs SET vocaloid_producer = ? WHERE song_id = ?",
                    (other[4], target[0]),
                )
            if other[3] and not target[3]:
                conn.execute(
                    "UPDATE songs SET is_vocaloid = 1 WHERE song_id = ?", (target[0],)
                )
    return merged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--batch-size", type=int, default=80)
    parser.add_argument("--sleep", type=float, default=6.0, help="リクエスト間隔（秒）")
    args = parser.parse_args()

    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        sys.exit("GEMINI_API_KEY が設定されていません。.env を確認してください。")

    client = genai.Client(api_key=api_key)
    conn = init_db(args.db)

    # 既存エイリアスを正規化キーで新規の song_mentions にも適用
    alias_by_key = {}
    for raw_title, raw_artist, song_id in conn.execute(
        "SELECT raw_title, raw_artist, song_id FROM song_aliases"
    ):
        alias_by_key.setdefault(norm_key(raw_title, raw_artist), song_id)

    unmapped = conn.execute(
        """SELECT DISTINCT m.title, COALESCE(m.artist, '')
           FROM song_mentions m
           WHERE m.song_id IS NULL AND TRIM(m.title) != ''
           ORDER BY m.title"""
    ).fetchall()

    rows = []
    for title, artist in unmapped:
        song_id = alias_by_key.get(norm_key(title, artist))
        if song_id is None:
            rows.append((title, artist))
        else:
            map_alias(conn, title, artist, song_id)
    conn.commit()

    if not rows:
        cleanup_noise(conn)
        clean_and_fill_songs(conn)
        apply_overrides(conn)
        merged = merge_duplicate_songs(conn)
        conn.commit()
        print(f"未正規化の曲はありません。重複統合{merged}件。")
        conn.close()
        return

    batches = [rows[i : i + args.batch_size] for i in range(0, len(rows), args.batch_size)]
    mapped_total = 0
    fallback_total = 0

    try:
        for batch_no, batch in enumerate(batches, 1):
            existing_text = load_existing_songs(conn)
            prompt = build_prompt(existing_text, batch)
            try:
                response = generate_with_retry(client, args.model, prompt)
                result = json.loads(response.text)
            except RateLimitExhausted as e:
                print(f"[STOP] {e} 残りは次回実行時に処理されます。")
                break
            except Exception as e:
                print(f"[ERROR] batch {batch_no}: {str(e)[:120]}")
                continue

            input_map = {}
            for t, a in batch:
                input_map.setdefault(norm_key(t, a), []).append((t, (a or "").strip()))
            mapped_pairs = set()

            for cs in result.get("songs", []):
                title = (cs.get("canonical_title") or "").strip()
                if not title:
                    continue
                artist = clean_artist(cs.get("canonical_artist"))
                song_id = get_or_create_song(
                    conn,
                    title,
                    artist,
                    bool(cs.get("is_vocaloid")),
                    clean_artist(cs.get("vocaloid_producer")),
                )
                for alias in cs.get("aliases", []):
                    raw_title = alias.get("raw_title", "")
                    raw_artist = (alias.get("raw_artist") or "").strip()
                    k = norm_key(raw_title, raw_artist)
                    for orig_title, orig_artist in input_map.get(k, []):
                        if (orig_title, orig_artist) in mapped_pairs:
                            continue
                        map_alias(conn, orig_title, orig_artist, song_id)
                        mapped_pairs.add((orig_title, orig_artist))
                        mapped_total += 1

            # LLMが漏らしたものは原文のまま登録
            for pairs in input_map.values():
                for raw_title, raw_artist in pairs:
                    if (raw_title, raw_artist) in mapped_pairs:
                        continue
                    song_id = get_or_create_song(conn, raw_title, raw_artist or None, False, None)
                    map_alias(conn, raw_title, raw_artist, song_id)
                    mapped_pairs.add((raw_title, raw_artist))
                    mapped_total += 1
                    fallback_total += 1

            conn.commit()
            print(f"[{batch_no}/{len(batches)}] {len(batch)}件 -> 割当{mapped_total}件")
            time.sleep(args.sleep)
    finally:
        cleanup_noise(conn)
        clean_and_fill_songs(conn)
        apply_overrides(conn)
        merged = merge_duplicate_songs(conn)
        conn.commit()
        song_count = conn.execute("SELECT COUNT(*) FROM songs").fetchone()[0]
        conn.close()

    print(
        f"完了: 割当{mapped_total}件 / うちフォールバック{fallback_total}件 / "
        f"重複統合{merged}件 / 楽曲マスタ{song_count}曲"
    )


if __name__ == "__main__":
    main()
