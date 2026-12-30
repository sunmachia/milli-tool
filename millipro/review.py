"""手動確認が必要な動画・曲をまとめたレビューリストを出力する。"""

import argparse
import csv
import os
import sqlite3
from datetime import datetime, timezone

from review_decisions import load_not_singing, load_reviewed, load_singing

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "milli.db")
DEFAULT_OUT = os.path.join(BASE_DIR, "output")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--out", default=DEFAULT_OUT)
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)
    conn = sqlite3.connect(args.db)
    manual_not_singing = load_not_singing(conn)
    manual_singing = load_singing(conn)
    manual_reviewed = load_reviewed(conn)

    rows = []

    def add(priority, category, channel, title, video_id, detail):
        if video_id in manual_reviewed:
            return
        rows.append(
            {
                "priority": priority,
                "category": category,
                "channel": channel,
                "title": title,
                "url": f"https://youtu.be/{video_id}",
                "detail": detail,
            }
        )

    # 1. 歌唱あり判定だが抽出曲が0曲、または歌枠・メドレーなのに1曲以下
    #    （1曲だけのカバー・ショートは正常なので除外）
    sql = """
        SELECT v.video_id, ch.name, v.title, cl.content_type, cl.confidence,
               COALESCE(e.song_count, 0) AS song_count
        FROM video_classifications cl
        JOIN videos v ON v.video_id = cl.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        LEFT JOIN song_extractions e ON e.video_id = v.video_id
        WHERE cl.is_singing = 1 AND (
            (cl.content_type IN ('karaoke_stream', 'medley') AND COALESCE(e.song_count, 0) <= 1)
            OR (cl.content_type IN ('cover', 'other_singing', 'singing_short', 'original_song')
                AND COALESCE(e.song_count, 0) = 0)
        )
        AND NOT (
            v.title LIKE '%当てろ%' OR v.title LIKE '%クイズ%'
            OR v.title LIKE '%難読歌詞%' OR v.title LIKE '%テスト%'
        )
        AND NOT EXISTS (
            SELECT 1 FROM external_setlists es
            WHERE es.video_id = v.video_id AND es.verified = 1
        )
        ORDER BY v.published_at DESC
    """
    for video_id, channel, title, ctype, conf, count in conn.execute(sql):
        if count == 0 and ctype in ("karaoke_stream", "cover", "medley"):
            priority = "P1"
        elif count <= 1 and ctype in ("karaoke_stream", "medley"):
            priority = "P1"
        else:
            priority = "P2"
        detail = f"種別:{ctype} 抽出{count}曲 判定信頼度{conf:.2f} / セトリコメントや概要欄を確認"
        add(priority, "1. 歌唱あり・抽出曲が0曲等", channel, title, video_id, detail)

    # 2. 歌唱なし判定だが歌関連キーワードがある
    sql = """
        SELECT DISTINCT v.video_id, ch.name, v.title, cl.confidence
        FROM video_classifications cl
        JOIN videos v ON v.video_id = cl.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        WHERE cl.is_singing = 0 AND (
            v.title LIKE '%歌枠%' OR v.title LIKE '%歌ってみた%'
            OR v.title LIKE '%cover%' OR v.title LIKE '%カバー%'
            OR v.title LIKE '%メドレー%' OR v.title LIKE '%歌唱%'
            OR v.title LIKE '%sing%' OR v.title LIKE '%歌う%'
            OR EXISTS (
                SELECT 1 FROM comments cm
                WHERE cm.video_id = v.video_id AND (
                    cm.text LIKE '%セトリ%' OR lower(cm.text) LIKE '%setlist%'
                    OR lower(cm.text) LIKE '%set list%'
                )
            )
        )
        AND NOT EXISTS (
            SELECT 1 FROM external_setlists es
            WHERE es.video_id = v.video_id AND es.verified = 1
        )
        ORDER BY v.published_at DESC
    """
    for video_id, channel, title, conf in conn.execute(sql):
        add(
            "P2",
            "2. 歌唱なし判定・歌関連キーワードあり",
            channel,
            title,
            video_id,
            f"判定信頼度{conf:.2f} / 歌唱の有無を確認",
        )

    # 3. 低確信度の曲抽出
    sql = """
        SELECT v.video_id, ch.name, v.title, m.title, m.artist,
               m.timestamp_sec, m.confidence, m.evidence
        FROM song_mentions m
        JOIN videos v ON v.video_id = m.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        WHERE m.confidence < 0.7
          AND NOT EXISTS (
              SELECT 1 FROM external_songs es
              JOIN external_setlists esl
                ON esl.video_id = es.video_id AND esl.source = es.source
              WHERE es.video_id = m.video_id AND esl.verified = 1
                AND es.import_status IN ('matched', 'missing_added')
                AND es.matched_song_id = m.song_id
          )
        ORDER BY m.confidence, v.published_at DESC
    """
    for video_id, channel, title, song, artist, sec, conf, evidence in conn.execute(sql):
        detail = f"曲:{song} / {artist or '不明'} / 確信度{conf:.2f} / 根拠:{(evidence or '')[:80]}"
        add("P3", "3. 低確信度の曲抽出", channel, title, video_id, detail)

    # 4. コメント取得不可
    sql = """
        SELECT v.video_id, ch.name, v.title
        FROM comment_fetches f
        JOIN videos v ON v.video_id = f.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        WHERE f.status = 'disabled'
          AND NOT EXISTS (
              SELECT 1 FROM external_setlists es
              WHERE es.video_id = v.video_id AND es.verified = 1
          )
        ORDER BY v.published_at DESC
    """
    for video_id, channel, title in conn.execute(sql):
        add("P3", "4. コメント取得不可", channel, title, video_id, "コメント非公開 / 概要欄・音声で確認")

    # 5. 歌唱以外（ダンス・クイズ・オリジナル曲利用など）の可能性
    sql = """
        SELECT v.video_id, ch.name, v.title, cl.content_type, cl.confidence
        FROM video_classifications cl
        JOIN videos v ON v.video_id = cl.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        WHERE cl.is_singing = 1 AND (
            v.title LIKE '%踊ってみた%' OR v.title LIKE '%ダンス%'
            OR v.title LIKE '%振り付け%' OR v.title LIKE '%クイズ%'
            OR v.title LIKE '%当てろ%' OR v.title LIKE '%テスト%'
            OR v.title LIKE '%オリ曲%' OR lower(v.title) LIKE '%original%'
        )
          AND NOT EXISTS (
              SELECT 1 FROM external_setlists es
              WHERE es.video_id = v.video_id AND es.verified = 1
          )
        ORDER BY v.published_at DESC
    """
    for video_id, channel, title, ctype, conf in conn.execute(sql):
        add(
            "P3",
            "5. 歌唱以外の可能性（ダンス・クイズ・オリ曲等）",
            channel,
            title,
            video_id,
            f"種別:{ctype} / 歌唱としてカウントするか確認",
        )

    # 6. 歌唱判定の確信度が低い
    sql = """
        SELECT v.video_id, ch.name, v.title, cl.content_type, cl.confidence
        FROM video_classifications cl
        JOIN videos v ON v.video_id = cl.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        WHERE cl.is_singing = 1 AND cl.confidence < 0.7
          AND NOT EXISTS (
              SELECT 1 FROM external_setlists es
              WHERE es.video_id = v.video_id AND es.verified = 1
          )
        ORDER BY cl.confidence, v.published_at DESC
    """
    for video_id, channel, title, ctype, conf in conn.execute(sql):
        add(
            "P3",
            "6. 歌唱判定の確信度が低い",
            channel,
            title,
            video_id,
            f"種別:{ctype} 信頼度{conf:.2f} / 歌唱の有無を確認",
        )

    # 7. 歌唱ありだが曲抽出未実行・エラー
    sql = """
        SELECT v.video_id, ch.name, v.title, COALESCE(e.status, '未抽出')
        FROM video_classifications cl
        JOIN videos v ON v.video_id = cl.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        LEFT JOIN song_extractions e ON e.video_id = v.video_id
        WHERE cl.is_singing = 1 AND (e.video_id IS NULL OR e.status != 'ok')
          AND NOT EXISTS (
              SELECT 1 FROM external_setlists es
              WHERE es.video_id = v.video_id AND es.verified = 1
          )
        ORDER BY v.published_at DESC
    """
    for video_id, channel, title, status in conn.execute(sql):
        add("P1", "7. 曲抽出が未完了", channel, title, video_id, f"ステータス:{status} / extract.py再実行")

    # サマリー
    total_videos = conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    classified = conn.execute("SELECT COUNT(*) FROM video_classifications").fetchone()[0]
    singing = conn.execute("SELECT COUNT(*) FROM video_classifications WHERE is_singing = 1").fetchone()[0]
    extracted = conn.execute("SELECT COUNT(*) FROM song_extractions WHERE status = 'ok'").fetchone()[0]
    fetched = conn.execute("SELECT COUNT(*) FROM comment_fetches").fetchone()[0]
    songs = conn.execute("SELECT COUNT(*) FROM song_mentions").fetchone()[0]
    ext_videos = conn.execute(
        "SELECT COUNT(DISTINCT video_id) FROM external_setlists"
    ).fetchone()[0]
    ext_verified = conn.execute(
        "SELECT COUNT(DISTINCT video_id) FROM external_setlists WHERE verified = 1"
    ).fetchone()[0]
    ext_unverified = ext_videos - ext_verified

    # CSV出力
    csv_path = os.path.join(args.out, "manual_review.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["priority", "category", "channel", "title", "url", "detail"])
        writer.writeheader()
        writer.writerows(rows)

    # Markdown出力
    lines = [
        "# 手動確認リスト",
        "",
        f"- 作成日時: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- 動画: {total_videos}本（分類済み {classified}本 / 歌唱あり {singing}本）",
        f"- コメント取得済み: {fetched}本 / 曲抽出済み: {extracted}本 / 曲記録: {songs}件",
        f"- 外部セトリで検証済み: {ext_verified}本（外部データあり {ext_videos}本 / 未検証 {ext_unverified}本）",
        f"- 手動確認済み: 歌唱なし {len(manual_not_singing)}本 / 歌唱あり {len(manual_singing)}本を除外",
        f"- 確認項目合計: {len(rows)}件",
        "",
    ]
    categories = []
    for r in rows:
        if r["category"] not in categories:
            categories.append(r["category"])
    for category in categories:
        items = [r for r in rows if r["category"] == category]
        lines.append(f"## {category}（{len(items)}件）")
        lines.append("")
        lines.append("| 優先度 | チャンネル | 動画 | 確認ポイント |")
        lines.append("|---|---|---|---|")
        for r in items:
            title = r["title"].replace("|", "｜")
            detail = r["detail"].replace("|", "｜")
            lines.append(
                f"| {r['priority']} | {r['channel']} | [{title}]({r['url']}) | {detail} |"
            )
        lines.append("")

    md_path = os.path.join(args.out, "manual_review.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    # チェックシート用（Excel等で開けるCSV＋Markdown）
    priority_order = {"P1": 0, "P2": 1, "P3": 2}
    sorted_rows = sorted(
        rows,
        key=lambda r: (
            priority_order.get(r["priority"], 9),
            r["category"],
            r["channel"],
            r["title"],
        ),
    )
    checklist_csv = os.path.join(args.out, "manual_review_checklist.csv")
    with open(checklist_csv, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "チェック",
                "優先度",
                "カテゴリ",
                "チャンネル",
                "動画タイトル",
                "URL",
                "確認ポイント",
                "判定",
                "メモ",
            ]
        )
        for r in sorted_rows:
            writer.writerow(
                [
                    "□",
                    r["priority"],
                    r["category"],
                    r["channel"],
                    r["title"],
                    r["url"],
                    r["detail"],
                    "",
                    "",
                ]
            )

    short_labels = {
        "1.": "曲抽出漏れ?",
        "2.": "歌唱なし判定",
        "3.": "低確信度の曲",
        "4.": "コメント不可",
        "5.": "非歌唱の可能性",
    }

    def short_category(category):
        return short_labels.get(category.split(" ", 1)[0], category)

    priority_counts = {p: 0 for p in ("P1", "P2", "P3")}
    for r in sorted_rows:
        priority_counts[r["priority"]] = priority_counts.get(r["priority"], 0) + 1

    checklist_lines = [
        "# 手動確認チェックシート",
        "",
        f"- 作成日時: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- 対象: 2026年動画 {total_videos}本 / 確認項目 **{len(rows)}件**",
        f"- 外部セトリ検証済み: {ext_verified}本（未検証 {ext_unverified}本） / 検証済み動画の確認項目は除外済み",
        f"- 手動確認済み: 歌唱なし {len(manual_not_singing)}本 / 歌唱あり {len(manual_singing)}本を除外",
        f"- 内訳: P1 {priority_counts.get('P1', 0)}件 / P2 {priority_counts.get('P2', 0)}件 / P3 {priority_counts.get('P3', 0)}件",
        "- 使い方: 各項目を確認し、済んだらチェック欄に ☑、判定（歌唱あり／歌唱なし／保留）とメモを記入してください。",
        "- スプレッドシートで使う場合は `manual_review_checklist.csv` をExcelやGoogleスプレッドシートで開いてください。",
        "- 詳細版: `manual_review.md` / `manual_review.csv`",
        "",
        "## 優先度の目安",
        "",
        "| 優先度 | 件数 | 意味 |",
        "|---|---:|---|",
        f"| P1 | {priority_counts.get('P1', 0)} | 歌枠・メドレーの抽出漏れなど、ランキングへの影響が大きい可能性がある項目 |",
        f"| P2 | {priority_counts.get('P2', 0)} | 歌唱ありだが曲が抽出できていない、または判定があいまいな項目 |",
        f"| P3 | {priority_counts.get('P3', 0)} | 低確信度の曲、非歌唱の可能性、コメント不可など |",
        "",
    ]

    for priority, label in (
        ("P1", "最優先"),
        ("P2", "次に確認"),
        ("P3", "余力で確認"),
    ):
        items = [r for r in sorted_rows if r["priority"] == priority]
        if not items:
            continue
        checklist_lines.append(f"## {priority}（{label}） {len(items)}件")
        checklist_lines.append("")
        checklist_lines.append("| 済 | チャンネル | 区分 | 動画タイトル | 確認ポイント | 判定・メモ |")
        checklist_lines.append("|---|---|---|---|---|---|")
        for r in items:
            title = r["title"].replace("|", "｜")
            detail = r["detail"].replace("|", "｜")
            checklist_lines.append(
                f"| ☐ | {r['channel']} | {short_category(r['category'])} | "
                f"[{title}]({r['url']}) | {detail} | |"
            )
        checklist_lines.append("")

    checklist_md = os.path.join(args.out, "manual_review_checklist.md")
    with open(checklist_md, "w", encoding="utf-8") as f:
        f.write("\n".join(checklist_lines) + "\n")

    conn.close()
    print(
        f"出力完了: {md_path} / {csv_path}（{len(rows)}件） / "
        f"{checklist_md} / {checklist_csv}"
    )


if __name__ == "__main__":
    main()
