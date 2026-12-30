"""曲抽出が0件の歌唱動画について、動画タイトルから既存楽曲を拾って追加する。

クイズ・テスト・チャレンジ系の動画は誤抽出を避けるため対象外。
曲名は既存の songs.canonical_title / song_aliases.raw_title と
単語境界付きで照合し、複数ヒット時は最も長い表記を優先する。
"""

import argparse
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone

from review_decisions import table_exists

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "milli.db")

# 動画タイトルに含まれていても曲名抽出の対象にしないキーワード
SKIP_TITLE_KEYWORDS = (
    "当てろ",
    "クイズ",
    "難読歌詞",
    "テスト",
    "ファンテスト",
    "歌詞に",
    "引いた言葉",
    "ランキング",
    "共通する歌詞",
    "共通点",
)

WORD_CHARS = set(
    "0123456789abcdefghijklmnopqrstuvwxyz"
    "あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわをん"
    "ぁぃぅぇぉゃゅょっ"
    "アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワヲン"
    "ァィゥェォャュョッー"
    "々"
)


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize(text):
    return unicodedata.normalize("NFKC", str(text or "")).strip().casefold()


def has_boundary_match(needle, haystack):
    if not needle:
        return False
    start = 0
    while True:
        index = haystack.find(needle, start)
        if index < 0:
            return False
        before = haystack[index - 1] if index > 0 else ""
        after_index = index + len(needle)
        after = haystack[after_index] if after_index < len(haystack) else ""
        if before not in WORD_CHARS and after not in WORD_CHARS:
            return True
        start = index + 1


def load_song_candidates(conn):
    """照合候補 (正規化曲名, 曲ID, 表示曲名, 表示アーティスト) を返す。"""
    candidates = {}
    for song_id, title, artist in conn.execute(
        "SELECT song_id, canonical_title, canonical_artist FROM songs"
    ):
        key = normalize(title)
        if len(key) < 2:
            continue
        candidates.setdefault(key, (song_id, title, artist))
    for raw_title, _raw_artist, song_id in conn.execute(
        "SELECT raw_title, raw_artist, song_id FROM song_aliases"
    ):
        key = normalize(raw_title)
        if len(key) < 2 or key in candidates:
            continue
        song = conn.execute(
            "SELECT canonical_title, canonical_artist FROM songs WHERE song_id = ?",
            (song_id,),
        ).fetchone()
        if not song:
            continue
        candidates[key] = (song_id, song[0], song[1])
    return candidates


def find_title_matches(video_title, candidates):
    haystack = normalize(video_title)
    matches = []
    for key, (song_id, title, artist) in candidates.items():
        if has_boundary_match(key, haystack):
            matches.append((len(key), song_id, title, artist, key))
    if not matches:
        return []
    # 最も長い曲名表記を優先（「ブレインロット」と「BRAIN」の同時ヒット等を防ぐ）
    matches.sort(reverse=True)
    longest = matches[0][0]
    top = [m for m in matches if m[0] == longest]
    if len({m[1] for m in top}) != 1:
        return []
    return top


def load_targets(conn):
    manual_filter = ""
    if table_exists(conn):
        manual_filter = (
            " AND NOT EXISTS (SELECT 1 FROM manual_review_decisions d "
            "WHERE d.video_id = v.video_id AND d.decision IN ('singing', 'not_singing'))"
        )
    sql = """
        SELECT v.video_id, ch.name, v.title, cl.content_type
        FROM video_classifications cl
        JOIN videos v ON v.video_id = cl.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        WHERE cl.is_singing = 1
          AND NOT EXISTS (
              SELECT 1 FROM song_mentions m WHERE m.video_id = v.video_id
          )
    """ + manual_filter + " ORDER BY v.published_at"
    return conn.execute(sql).fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="DBへ反映する（指定しない場合はdry-run）",
    )
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    candidates = load_song_candidates(conn)
    targets = load_targets(conn)
    planned = []
    skipped_keywords = 0
    for video_id, channel, title, content_type in targets:
        if any(keyword in title for keyword in SKIP_TITLE_KEYWORDS):
            skipped_keywords += 1
            continue
        matches = find_title_matches(title, candidates)
        if not matches:
            continue
        _, song_id, song_title, artist, matched_key = matches[0]
        planned.append(
            {
                "video_id": video_id,
                "channel": channel,
                "video_title": title,
                "content_type": content_type,
                "song_id": song_id,
                "song_title": song_title,
                "artist": artist,
                "matched_key": matched_key,
            }
        )

    print(f"0曲の歌唱動画: {len(targets)}本 / キーワード除外: {skipped_keywords}本")
    print(f"タイトルから曲名を特定: {len(planned)}本")
    for item in planned:
        print(
            f"  {item['video_id']} | {item['channel']} | "
            f"{item['song_title']} / {item['artist'] or '不明'} "
            f"<= {item['video_title'][:70]}"
        )

    if not args.apply:
        print("dry-run のためDBは変更していません。反映するには --apply を付けてください。")
        conn.close()
        return

    now = now_iso()
    conn.execute("BEGIN")
    try:
        for item in planned:
            evidence = f"動画タイトルから抽出: {item['video_title']}"[:300]
            conn.execute(
                """INSERT INTO song_mentions
                   (video_id, title, artist, timestamp_sec, source, evidence,
                    confidence, model, extracted_at, song_id)
                   VALUES (?, ?, ?, NULL, 'title', ?, 0.8, 'title-rule', ?, ?)""",
                (
                    item["video_id"],
                    item["song_title"],
                    item["artist"],
                    evidence,
                    now,
                    item["song_id"],
                ),
            )
            mention_count = conn.execute(
                "SELECT COUNT(*) FROM song_mentions WHERE video_id = ?",
                (item["video_id"],),
            ).fetchone()[0]
            conn.execute(
                """INSERT INTO song_extractions
                   (video_id, status, song_count, error, raw_json, extracted_at)
                   VALUES (?, 'ok', ?, NULL, NULL, ?)
                   ON CONFLICT(video_id) DO UPDATE SET
                     status = 'ok',
                     song_count = excluded.song_count,
                     error = NULL,
                     extracted_at = excluded.extracted_at""",
                (item["video_id"], mention_count, now),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    conn.close()
    print(f"反映完了: {len(planned)}本にmentionを追加しました。")


if __name__ == "__main__":
    main()
