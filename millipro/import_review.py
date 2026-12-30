"""手動確認チェックシート（xlsx / csv）の判定をDBへ取り込む。

判定欄:
- n / no / 歌唱なし などの否定 -> not_singing
- y / yes / 歌唱あり などの肯定 -> singing
- 保留 / hold -> hold

not_singing は manual_review_decisions に保存し、動画分類を歌唱なしへ更新、
抽出済みの song_mentions を削除する。review.py はこの動画を再掲しない。
singing はメモ欄の「曲名 / アーティスト / タイムスタンプ」を解析して
song_mentions に追加・更新する（source='manual_review'）。
"""

import argparse
import csv
import os
import re
import sqlite3
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone

from review_decisions import ensure_table, load_decisions

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "milli.db")
VIDEO_ID_RE = re.compile(r"(?:youtu\.be/|v=|/shorts/)([A-Za-z0-9_-]{11})")

NOT_SINGING_VALUES = {
    "n",
    "no",
    "×",
    "✕",
    "✗",
    "なし",
    "無",
    "歌唱なし",
    "not_singing",
    "notsinging",
    "false",
    "0",
    "非歌唱",
}
SINGING_VALUES = {
    "y",
    "yes",
    "○",
    "◯",
    "〇",
    "あり",
    "歌唱あり",
    "singing",
    "true",
    "1",
}
HOLD_VALUES = {"保留", "hold", "pending", "h", "?"}
TIMESTAMP_RE = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2})$")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_decision(raw):
    value = str(raw or "").strip()
    if not value:
        return None
    key = re.sub(r"\s+", "", value).casefold()
    if key in HOLD_VALUES:
        return "hold"
    # 「歌唱あり？」のような疑問符付きの記入も歌唱ありとして扱う
    key = key.rstrip("?？")
    if key in NOT_SINGING_VALUES:
        return "not_singing"
    if key in SINGING_VALUES:
        return "singing"
    return "unknown"


def norm_song_title(title):
    return unicodedata.normalize("NFKC", str(title or "")).strip().casefold()


def parse_timestamp(value):
    text = str(value or "").strip()
    match = TIMESTAMP_RE.match(text)
    if not match:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    if minutes >= 60 or seconds >= 60:
        return None
    return hours * 3600 + minutes * 60 + seconds


def parse_song_lines(memo):
    """メモ欄を (title, artist, timestamp_sec, raw_line) のリストへ変換する。"""
    songs = []
    errors = []
    for raw_line in str(memo or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # 基本形式は「曲名 / アーティスト / タイムスタンプ」。
        # タイムスタンプなしの2要素、タブ区切り、全角斜線・全角スペース区切りにも対応する。
        normalized_line = line.replace("／", " / ")
        if re.search(r"[/／]", normalized_line) or "\t" in normalized_line:
            parts = [
                part.strip()
                for part in re.split(r"\s*/\s*|\t+", normalized_line)
                if part.strip()
            ]
        else:
            parts = [
                part.strip()
                for part in re.split(r"\s*\u3000\s*", normalized_line)
                if part.strip()
            ]
        title = parts[0] if parts else ""
        if not title:
            errors.append(line)
            continue
        timestamp_sec = None
        rest = parts[1:]
        if rest:
            maybe_ts = parse_timestamp(rest[-1])
            if maybe_ts is not None:
                timestamp_sec = maybe_ts
                rest = rest[:-1]
            elif len(parts) >= 3 and ":" in rest[-1]:
                errors.append(f"タイムスタンプを解釈できません: {line}")
                continue
        artist = " / ".join(part for part in rest if part).strip() or None
        songs.append(
            {
                "title": title,
                "artist": artist,
                "timestamp_sec": timestamp_sec,
                "raw": line,
            }
        )
    return songs, errors


def merge_songs(target, incoming):
    existing_keys = {
        (norm_song_title(song["title"]), song.get("timestamp_sec")) for song in target
    }
    for song in incoming:
        key = (norm_song_title(song["title"]), song.get("timestamp_sec"))
        if key in existing_keys:
            continue
        existing_keys.add(key)
        target.append(song)


def norm_artist(artist):
    return unicodedata.normalize("NFKC", str(artist or "")).strip().casefold()


def compact_title(value):
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    return "".join(ch for ch in text if ch.isalnum() or ch == "ー")


VERSION_SUFFIX_RE = re.compile(
    r"\s*(?:[\(（\[【][^\)）\]】]*[\)）\]】]|(?:part|パート)\s*\d+)\s*$",
    re.IGNORECASE,
)
REMIX_WORD_RE = re.compile(r"remix|mix|ver\.?|version|acoustic|アレンジ|リミックス", re.IGNORECASE)


def strip_version_suffix(title):
    text = str(title or "").strip()
    while True:
        updated = VERSION_SUFFIX_RE.sub("", text).strip()
        if updated == text:
            return text
        text = updated


class SongResolver:
    """既存の songs / song_aliases から曲名・アーティスト表記を解決する。"""

    def __init__(self, conn):
        self.alias_by_pair = {}
        self.alias_by_title = {}
        self.songs_by_title = {}
        self.songs_by_compact = {}
        self.alias_by_compact = {}
        for song_id, title, artist in conn.execute(
            "SELECT song_id, canonical_title, canonical_artist FROM songs"
        ):
            self.songs_by_title.setdefault(norm_song_title(title), []).append(
                (song_id, clean_artist_name(artist))
            )
            key = compact_title(title)
            if key:
                self.songs_by_compact.setdefault(key, set()).add(song_id)
        for raw_title, raw_artist, song_id in conn.execute(
            "SELECT raw_title, raw_artist, song_id FROM song_aliases"
        ):
            self.alias_by_pair.setdefault(
                (norm_song_title(raw_title), norm_artist(raw_artist)), set()
            ).add(song_id)
            self.alias_by_title.setdefault(norm_song_title(raw_title), set()).add(song_id)
            key = compact_title(raw_title)
            if key:
                self.alias_by_compact.setdefault(key, set()).add(song_id)

    @staticmethod
    def _unique(values):
        return next(iter(values)) if len(values) == 1 else None

    def _from_title_exact(self, title, artist):
        key = norm_song_title(title)
        matches = self.songs_by_title.get(key) or []
        if not matches:
            return None
        if artist:
            wanted = norm_artist(artist)
            for song_id, canonical_artist in matches:
                if norm_artist(canonical_artist) == wanted:
                    return song_id
        ids = {song_id for song_id, _ in matches}
        return self._unique(ids)

    def _resolve_once(self, title, artist):
        pair = (norm_song_title(title), norm_artist(artist))
        found = self._unique(self.alias_by_pair.get(pair, set()))
        if found is not None:
            return found
        found = self._from_title_exact(title, artist)
        if found is not None:
            return found
        found = self._unique(self.alias_by_title.get(norm_song_title(title), set()))
        if found is not None:
            return found
        return None

    def resolve(self, title, artist):
        found = self._resolve_once(title, artist)
        if found is not None:
            return found

        # 括弧書きのバージョン表記・Part表記を除いた曲名で再照合
        base_title = strip_version_suffix(title)
        if base_title and base_title != title:
            found = self._resolve_once(base_title, artist)
            if found is not None:
                return found

        # 句読点・空白・記号の違いを無視して照合（Loveit? / アンタに言ってんの!!! など）
        for candidate in (title, base_title):
            key = compact_title(candidate)
            if not key:
                continue
            found = self._unique(self.songs_by_compact.get(key, set()))
            if found is not None:
                return found
            found = self._unique(self.alias_by_compact.get(key, set()))
            if found is not None:
                return found

        # 「メルト CPK! Remix」のようなリミックス表記は元曲へ寄せる
        if REMIX_WORD_RE.search(str(title or "")):
            norm_text = unicodedata.normalize("NFKC", str(title or "")).strip().casefold()
            candidates = set()
            for canonical_key, matches in self.songs_by_title.items():
                if not canonical_key or len(canonical_key) < 2:
                    continue
                if canonical_key in norm_text:
                    ids = {song_id for song_id, _ in matches}
                    candidates.update(ids)
            found = self._unique(candidates)
            if found is not None:
                return found
        return None


def clean_artist_name(value):
    text = str(value or "").strip()
    return text or None


def plan_video_mentions(conn, resolver, video_id, songs):
    """manual memo の曲を既存mentionと突き合わせ、更新・追加の操作一覧を返す。"""
    existing = []
    for row_id, title, artist, timestamp_sec, song_id, source in conn.execute(
        """SELECT id, title, artist, timestamp_sec, song_id, source
           FROM song_mentions WHERE video_id = ? ORDER BY id""",
        (video_id,),
    ):
        existing.append(
            {
                "id": row_id,
                "title": title,
                "artist": artist,
                "timestamp_sec": timestamp_sec,
                "song_id": song_id,
                "source": source,
            }
        )

    actions = []
    for song in songs:
        title = song["title"]
        artist = song.get("artist")
        timestamp_sec = song.get("timestamp_sec")
        resolved_song_id = resolver.resolve(title, artist)
        title_key = norm_song_title(title)
        matched = None
        for item in existing:
            if norm_song_title(item["title"]) != title_key:
                continue
            if (
                item["timestamp_sec"] is None
                or timestamp_sec is None
                or item["timestamp_sec"] == timestamp_sec
            ):
                matched = item
                break

        if matched is not None:
            matched["artist"] = matched["artist"] or artist
            if matched["timestamp_sec"] is None:
                matched["timestamp_sec"] = timestamp_sec
            matched["song_id"] = matched["song_id"] or resolved_song_id
            actions.append(
                {
                    "kind": "update",
                    "id": matched["id"],
                    "title": matched["title"],
                    "artist": matched["artist"],
                    "timestamp_sec": matched["timestamp_sec"],
                    "song_id": matched["song_id"],
                    "raw": song["raw"],
                }
            )
            continue

        new_item = {
            "id": None,
            "title": title,
            "artist": artist,
            "timestamp_sec": timestamp_sec,
            "song_id": resolved_song_id,
            "source": "manual_review",
        }
        existing.append(new_item)
        actions.append(
            {
                "kind": "insert",
                "id": None,
                "title": title,
                "artist": artist,
                "timestamp_sec": timestamp_sec,
                "song_id": resolved_song_id,
                "raw": song["raw"],
            }
        )
    return actions


def cell_text(value):
    if value is None:
        return ""
    return str(value).strip()


def read_table(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        try:
            import openpyxl

            wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
            ws = wb.active
            rows = [
                [cell_text(value) for value in row]
                for row in ws.iter_rows(values_only=True)
            ]
            wb.close()
        except ImportError:
            raise SystemExit(
                "xlsxを読むには openpyxl が必要です: pip install -r requirements.txt"
            )
    elif ext == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = [[cell_text(value) for value in row] for row in csv.reader(f)]
    else:
        raise SystemExit(f"対応していないファイル形式です: {path}")
    if not rows:
        raise SystemExit(f"空のファイルです: {path}")
    return rows[0], rows[1:]


def find_column(headers, keywords, required=False, label=""):
    for index, header in enumerate(headers):
        low = header.casefold()
        if any(keyword.casefold() in low for keyword in keywords):
            return index
    if required:
        raise SystemExit(f"列が見つかりません: {label or '/'.join(keywords)}")
    return None


def get_cell(row, index):
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def parse_input(path):
    headers, rows = read_table(path)
    url_col = find_column(headers, ("url",), required=True, label="URL")
    decision_col = find_column(headers, ("判定",), required=True, label="判定")
    memo_col = find_column(headers, ("メモ",))
    title_col = find_column(headers, ("動画タイトル", "タイトル"))
    priority_col = find_column(headers, ("優先度",))
    category_col = find_column(headers, ("カテゴリ",))
    channel_col = find_column(headers, ("チャンネル",))

    entries = {}
    warnings = []
    errors = []
    annotated_rows = 0

    for row_number, row in enumerate(rows, start=2):
        url = get_cell(row, url_col)
        raw_decision = get_cell(row, decision_col)
        memo = get_cell(row, memo_col)
        if not raw_decision and not memo:
            continue
        annotated_rows += 1
        if not raw_decision:
            warnings.append(
                f"{row_number}行目: メモのみで判定が空のためスキップ: {memo[:60]}"
            )
            continue
        decision = normalize_decision(raw_decision)
        if decision in (None, "unknown"):
            errors.append(
                f"{row_number}行目: 判定を解釈できません: {raw_decision!r}"
            )
            continue
        match = VIDEO_ID_RE.search(url)
        if not match:
            errors.append(f"{row_number}行目: URLから動画IDを取得できません: {url}")
            continue
        video_id = match.group(1)
        entry = entries.get(video_id)
        if entry is None:
            entry = {
                "video_id": video_id,
                "decision": decision,
                "raw_decisions": set(),
                "memos": [],
                "songs": [],
                "rows": [],
                "titles": [],
                "priorities": set(),
                "categories": set(),
                "channels": set(),
            }
            entries[video_id] = entry
        elif entry["decision"] != decision:
            errors.append(
                f"{row_number}行目: 同じ動画 {video_id} に異なる判定 "
                f"{entry['decision']} / {decision}"
            )
            continue
        entry["raw_decisions"].add(raw_decision)
        if memo and memo not in entry["memos"]:
            entry["memos"].append(memo)
        if memo and decision == "singing":
            parsed_songs, song_errors = parse_song_lines(memo)
            for message in song_errors:
                errors.append(f"{row_number}行目: {message}")
            merge_songs(entry["songs"], parsed_songs)
        entry["rows"].append(row_number)
        title = get_cell(row, title_col)
        if title:
            entry["titles"].append(title)
        priority = get_cell(row, priority_col)
        if priority:
            entry["priorities"].add(priority)
        category = get_cell(row, category_col)
        if category:
            entry["categories"].add(category)
        channel = get_cell(row, channel_col)
        if channel:
            entry["channels"].add(channel)

    return entries, annotated_rows, warnings, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", help="チェックシートの xlsx / csv")
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument(
        "--round",
        default=None,
        help="ラウンド名（既定: ファイル名から拡張子を除いたもの）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="DBへ反映する（指定しない場合はdry-run）",
    )
    args = parser.parse_args()

    all_entries = {}
    total_rows = 0
    all_warnings = []
    all_errors = []
    for path in args.files:
        entries, annotated_rows, warnings, errors = parse_input(path)
        total_rows += annotated_rows
        all_warnings.extend(f"{path}: {message}" for message in warnings)
        all_errors.extend(f"{path}: {message}" for message in errors)
        round_name = args.round or os.path.splitext(os.path.basename(path))[0]
        for video_id, entry in entries.items():
            if video_id in all_entries:
                existing = all_entries[video_id]
                if existing["decision"] != entry["decision"]:
                    all_errors.append(
                        f"{path}: 動画 {video_id} の判定がファイル間で異なります"
                    )
                    continue
                existing["raw_decisions"].update(entry["raw_decisions"])
                existing["rows"].extend(entry["rows"])
                existing["titles"].extend(entry["titles"])
                for key in ("memos",):
                    for memo in entry[key]:
                        if memo not in existing[key]:
                            existing[key].append(memo)
                for key in ("priorities", "categories", "channels"):
                    existing[key].update(entry[key])
                for song in entry.get("songs", []):
                    merge_songs(existing["songs"], [song])
            else:
                entry["round"] = round_name
                entry["source_file"] = os.path.basename(path)
                all_entries[video_id] = entry

    for message in all_warnings:
        print(f"[warn] {message}")
    if all_errors:
        for message in all_errors:
            print(f"[error] {message}", file=sys.stderr)
        raise SystemExit("入力エラーがあるため処理を中止しました。")

    conn = sqlite3.connect(args.db)
    existing_decisions = load_decisions(conn)
    db_videos = {row[0] for row in conn.execute("SELECT video_id FROM videos")}

    decision_counts = Counter(entry["decision"] for entry in all_entries.values())
    missing = sorted(set(all_entries) - db_videos)
    if missing:
        print(f"[warn] DBに存在しない動画ID: {', '.join(missing)}")

    resolver = SongResolver(conn)
    would_delete_mentions = 0
    currently_singing = 0
    new_count = 0
    changed_count = 0
    plans = {}
    mention_inserts = 0
    mention_updates = 0
    singing_videos = 0
    unresolved_pairs = set()
    for video_id, entry in all_entries.items():
        if video_id not in db_videos:
            continue
        if video_id not in existing_decisions:
            new_count += 1
        elif existing_decisions[video_id] != entry["decision"]:
            changed_count += 1
        if entry["decision"] == "not_singing":
            row = conn.execute(
                """SELECT cl.is_singing, COALESCE(e.song_count, 0),
                          (SELECT COUNT(*) FROM song_mentions m WHERE m.video_id = ?)
                   FROM videos v
                   LEFT JOIN video_classifications cl ON cl.video_id = v.video_id
                   LEFT JOIN song_extractions e ON e.video_id = v.video_id
                   WHERE v.video_id = ?""",
                (video_id, video_id),
            ).fetchone()
            if row and row[0] == 1:
                currently_singing += 1
            if row:
                would_delete_mentions += row[2]
        elif entry["decision"] == "singing":
            singing_videos += 1
            actions = plan_video_mentions(conn, resolver, video_id, entry["songs"])
            plans[video_id] = actions
            for action in actions:
                if action["kind"] == "insert":
                    mention_inserts += 1
                else:
                    mention_updates += 1
                if action["song_id"] is None:
                    unresolved_pairs.add(
                        (norm_song_title(action["title"]), norm_artist(action["artist"]))
                    )

    print(
        f"チェック行: {total_rows}行 / 対象動画: {len(all_entries)}本 "
        f"({dict(decision_counts)})"
    )
    print(
        f"既存判定: {len(existing_decisions)}本 / 新規: {new_count}本 / "
        f"判定変更: {changed_count}本 / DB未収録: {len(missing)}本"
    )
    print(
        f"not_singing: 現在歌唱あり {currently_singing}本 / "
        f"削除対象mention {would_delete_mentions}件"
    )
    print(
        f"singing: 対象 {singing_videos}本 / mention追加予定 {mention_inserts}件 / "
        f"既存mention更新 {mention_updates}件 / 新曲候補 {len(unresolved_pairs)}組"
    )
    if unresolved_pairs:
        for title_key, artist_key in sorted(unresolved_pairs):
            print(f"  [new song] {title_key} / {artist_key or '不明'}")

    if not args.apply:
        print("dry-run のためDBは変更していません。反映するには --apply を付けてください。")
        conn.close()
        return

    removed_mentions = 0
    updated_singing = 0
    updated_to_singing = 0
    inserted_mentions = 0
    updated_mentions = 0
    upserted = 0
    now = now_iso()
    conn.execute("BEGIN")
    try:
        ensure_table(conn)
        for video_id, entry in all_entries.items():
            if video_id not in db_videos:
                continue
            decision = entry["decision"]
            memo = "\n".join(entry["memos"])
            raw_decision = " / ".join(sorted(entry["raw_decisions"]))
            conn.execute(
                """INSERT INTO manual_review_decisions
                   (video_id, decision, raw_decision, memo, round, source_file, reviewed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(video_id) DO UPDATE SET
                     decision = excluded.decision,
                     raw_decision = excluded.raw_decision,
                     memo = excluded.memo,
                     round = excluded.round,
                     source_file = excluded.source_file,
                     reviewed_at = excluded.reviewed_at""",
                (
                    video_id,
                    decision,
                    raw_decision,
                    memo,
                    entry["round"],
                    entry["source_file"],
                    now,
                ),
            )
            upserted += 1
            if decision == "not_singing":
                cur = conn.execute(
                    "DELETE FROM song_mentions WHERE video_id = ?", (video_id,)
                )
                removed_mentions += cur.rowcount
                conn.execute(
                    """INSERT INTO song_extractions
                       (video_id, status, song_count, error, raw_json, extracted_at)
                       VALUES (?, 'ok', 0, NULL, NULL, ?)
                       ON CONFLICT(video_id) DO UPDATE SET
                         status = 'ok',
                         song_count = 0,
                         error = NULL,
                         extracted_at = excluded.extracted_at""",
                    (video_id, now),
                )
                reason = f"手動確認({entry['round']}): 歌唱なし"
                if memo:
                    reason += f" / メモ: {memo[:250]}"
                old = conn.execute(
                    "SELECT is_singing FROM video_classifications WHERE video_id = ?",
                    (video_id,),
                ).fetchone()
                conn.execute(
                    """INSERT INTO video_classifications
                       (video_id, is_singing, content_type, confidence, reason, model, classified_at)
                       VALUES (?, 0, 'none', 1.0, ?, 'manual-review', ?)
                       ON CONFLICT(video_id) DO UPDATE SET
                         is_singing = 0,
                         content_type = 'none',
                         confidence = 1.0,
                         reason = excluded.reason,
                         model = 'manual-review',
                         classified_at = excluded.classified_at""",
                    (video_id, reason, now),
                )
                if not old or old[0] != 0:
                    updated_singing += 1
            elif decision == "singing":
                for action in plans.get(video_id, []):
                    evidence = f"手動確認({entry['round']}): {action['raw']}"[:300]
                    if action["kind"] == "update":
                        conn.execute(
                            """UPDATE song_mentions
                               SET artist = ?, timestamp_sec = ?, song_id = ?,
                                   source = 'manual_review', evidence = ?,
                                   confidence = 1.0, model = 'manual-review',
                                   extracted_at = ?
                               WHERE id = ?""",
                            (
                                action["artist"],
                                action["timestamp_sec"],
                                action["song_id"],
                                evidence,
                                now,
                                action["id"],
                            ),
                        )
                        updated_mentions += 1
                    else:
                        conn.execute(
                            """INSERT INTO song_mentions
                               (video_id, title, artist, timestamp_sec, source, evidence,
                                confidence, model, extracted_at, song_id)
                               VALUES (?, ?, ?, ?, 'manual_review', ?, 1.0,
                                       'manual-review', ?, ?)""",
                            (
                                video_id,
                                action["title"],
                                action["artist"],
                                action["timestamp_sec"],
                                evidence,
                                now,
                                action["song_id"],
                            ),
                        )
                        inserted_mentions += 1

                mention_count = conn.execute(
                    "SELECT COUNT(*) FROM song_mentions WHERE video_id = ?", (video_id,)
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
                    (video_id, mention_count, now),
                )
                reason = f"手動確認({entry['round']}): 歌唱あり"
                if raw_decision:
                    reason += f"（{raw_decision}）"
                old = conn.execute(
                    "SELECT is_singing, content_type FROM video_classifications WHERE video_id = ?",
                    (video_id,),
                ).fetchone()
                content_type = old[1] if old and old[1] not in (None, "", "none") else "cover"
                conn.execute(
                    """INSERT INTO video_classifications
                       (video_id, is_singing, content_type, confidence, reason, model, classified_at)
                       VALUES (?, 1, ?, 1.0, ?, 'manual-review', ?)
                       ON CONFLICT(video_id) DO UPDATE SET
                         is_singing = 1,
                         content_type = excluded.content_type,
                         confidence = 1.0,
                         reason = excluded.reason,
                         model = 'manual-review',
                         classified_at = excluded.classified_at""",
                    (video_id, content_type, reason, now),
                )
                if not old or old[0] != 1:
                    updated_to_singing += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    print(
        f"反映完了: 判定 {upserted}本を保存 / "
        f"歌唱あり→歌唱なし {updated_singing}本 / mention削除 {removed_mentions}件 / "
        f"歌唱なし→歌唱あり {updated_to_singing}本"
    )
    if decision_counts.get("singing"):
        print(
            f"singing: mention追加 {inserted_mentions}件 / 既存mention更新 {updated_mentions}件"
        )
        if unresolved_pairs:
            print(
                f"[note] 新曲候補 {len(unresolved_pairs)}組は song_id 未割当です。"
                " normalize.py で正規化・楽曲マスタ登録してください。"
            )
    conn.close()


if __name__ == "__main__":
    main()
