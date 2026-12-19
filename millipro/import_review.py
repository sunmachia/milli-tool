"""手動確認チェックシート（xlsx / csv）の判定をDBへ取り込む。

判定欄:
- n / no / 歌唱なし などの否定 -> not_singing
- y / yes / 歌唱あり などの肯定 -> singing
- 保留 / hold -> hold

not_singing は manual_review_decisions に保存し、動画分類を歌唱なしへ更新、
抽出済みの song_mentions を削除する。review.py はこの動画を再掲しない。
singing は判定のみ保存する（曲名・時刻のmention追加は別途対応）。
"""

import argparse
import csv
import os
import re
import sqlite3
import sys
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


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_decision(raw):
    value = str(raw or "").strip()
    if not value:
        return None
    key = re.sub(r"\s+", "", value).casefold()
    if key in NOT_SINGING_VALUES:
        return "not_singing"
    if key in SINGING_VALUES:
        return "singing"
    if key in HOLD_VALUES:
        return "hold"
    return "unknown"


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

    would_delete_mentions = 0
    currently_singing = 0
    new_count = 0
    changed_count = 0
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

    if not args.apply:
        print("dry-run のためDBは変更していません。反映するには --apply を付けてください。")
        conn.close()
        return

    removed_mentions = 0
    updated_singing = 0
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
                    "UPDATE song_extractions SET song_count = 0 WHERE video_id = ?",
                    (video_id,),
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
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    print(
        f"反映完了: 判定 {upserted}本を保存 / 歌唱あり→歌唱なし {updated_singing}本 / "
        f"mention削除 {removed_mentions}件"
    )
    if decision_counts.get("singing"):
        print(
            f"[note] singing判定 {decision_counts['singing']}本は判定のみ保存しました。"
            "曲名・時刻のmention追加は別途対応が必要です。"
        )
    conn.close()


if __name__ == "__main__":
    main()
