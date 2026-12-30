"""歌唱楽曲ランキングを集計し、MarkdownとCSVで出力する。"""

import argparse
import csv
import os
import sqlite3
from datetime import datetime, timezone

from review_decisions import table_exists

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "milli.db")
DEFAULT_OUT = os.path.join(BASE_DIR, "output")
TALENT_KINDS = ("talent",)


QUIZ_FILTER = (
    "NOT (v.title LIKE '%当てろ%' OR v.title LIKE '%クイズ%' "
    "OR v.title LIKE '%難読歌詞%' OR v.title LIKE '%テスト%')"
)


def fetch_ranking(
    conn, vocaloid_only=False, limit=None, content_types=None, kinds=TALENT_KINDS
):
    joins = ""
    conditions = [
        "ch.kind IN (%s)" % ",".join("?" * len(kinds)),
        QUIZ_FILTER,
        "m.confidence >= 0.5",
    ]
    if table_exists(conn):
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM manual_review_decisions d "
            "WHERE d.video_id = m.video_id AND d.decision = 'not_singing')"
        )
    params = list(kinds)
    if content_types:
        joins = " JOIN video_classifications vc ON vc.video_id = m.video_id"
        conditions.append("vc.content_type IN (%s)" % ",".join("?" * len(content_types)))
        params.extend(content_types)
    if vocaloid_only:
        conditions.append("s.is_vocaloid = 1")
    sql = f"""
        SELECT s.song_id, s.canonical_title,
               CASE WHEN s.is_vocaloid = 1
                    THEN COALESCE(NULLIF(s.vocaloid_producer, ''), NULLIF(s.canonical_artist, ''), '不明')
                    ELSE COALESCE(NULLIF(s.canonical_artist, ''), NULLIF(s.vocaloid_producer, ''), '不明')
               END AS artist,
               s.is_vocaloid,
               COUNT(*) AS performances,
               COUNT(DISTINCT m.video_id) AS videos,
               COUNT(DISTINCT v.channel_id) AS members
        FROM song_mentions m
        JOIN songs s ON s.song_id = m.song_id
        JOIN videos v ON v.video_id = m.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        {joins}
        WHERE {" AND ".join(conditions)}
        GROUP BY s.song_id
        ORDER BY performances DESC, videos DESC, s.canonical_title
    """
    if limit:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


def fetch_member_ranking(conn):
    manual_filter = ""
    if table_exists(conn):
        manual_filter = (
            " AND NOT EXISTS (SELECT 1 FROM manual_review_decisions d "
            "WHERE d.video_id = m.video_id AND d.decision = 'not_singing')"
        )
    sql = """
        SELECT ch.name, s.canonical_title,
               CASE WHEN s.is_vocaloid = 1
                    THEN COALESCE(NULLIF(s.vocaloid_producer, ''), NULLIF(s.canonical_artist, ''), '不明')
                    ELSE COALESCE(NULLIF(s.canonical_artist, ''), NULLIF(s.vocaloid_producer, ''), '不明')
               END AS artist,
               COUNT(*) AS performances
        FROM song_mentions m
        JOIN songs s ON s.song_id = m.song_id
        JOIN videos v ON v.video_id = m.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        WHERE ch.kind = 'talent' AND m.confidence >= 0.5 AND """ + QUIZ_FILTER + manual_filter + """
        GROUP BY ch.channel_id, s.song_id
        ORDER BY ch.name, performances DESC, s.canonical_title
    """
    return conn.execute(sql).fetchall()


def markdown_table(rows, vocaloid=False):
    header = "| 順位 | 曲名 | アーティスト | 歌唱回数 | 歌唱動画数 | 歌唱メンバー数 |"
    separator = "|---:|---|---|---:|---:|---:|"
    lines = [header, separator]
    for i, row in enumerate(rows, 1):
        _, title, artist, is_voc, perf, vids, members = row
        lines.append(f"| {i} | {title} | {artist} | {perf} | {vids} | {members} |")
    return "\n".join(lines)


def write_csv(path, header, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--top", type=int, default=30)
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)
    conn = sqlite3.connect(args.db)

    overall = fetch_ranking(conn)
    vocaloid = fetch_ranking(conn, vocaloid_only=True)
    short_vocaloid = fetch_ranking(
        conn,
        vocaloid_only=True,
        content_types=("singing_short", "medley"),
    )
    official = fetch_ranking(conn, kinds=("official", "official_clips"))
    members = fetch_member_ranking(conn)

    unnormalized = conn.execute(
        "SELECT COUNT(*) FROM song_mentions WHERE song_id IS NULL"
    ).fetchone()[0]

    write_csv(
        os.path.join(args.out, "ranking_overall.csv"),
        ["rank", "song", "artist", "is_vocaloid", "performances", "videos", "members"],
        [
            [i, title, artist, is_voc, perf, vids, mem]
            for i, (_, title, artist, is_voc, perf, vids, mem) in enumerate(overall, 1)
        ],
    )
    write_csv(
        os.path.join(args.out, "ranking_vocaloid.csv"),
        ["rank", "song", "artist", "performances", "videos", "members"],
        [
            [i, title, artist, perf, vids, mem]
            for i, (_, title, artist, _, perf, vids, mem) in enumerate(vocaloid, 1)
        ],
    )
    member_rows = []
    member_counts = {}
    for name, title, artist, perf in members:
        member_counts[name] = member_counts.get(name, 0) + 1
        member_rows.append([name, member_counts[name], title, artist, perf])
    write_csv(
        os.path.join(args.out, "ranking_short_vocaloid.csv"),
        ["rank", "song", "artist", "performances", "videos", "members"],
        [
            [i, title, artist, perf, vids, mem]
            for i, (_, title, artist, _, perf, vids, mem) in enumerate(short_vocaloid, 1)
        ],
    )
    write_csv(
        os.path.join(args.out, "ranking_official.csv"),
        ["rank", "song", "artist", "is_vocaloid", "performances", "videos", "members"],
        [
            [i, title, artist, is_voc, perf, vids, mem]
            for i, (_, title, artist, is_voc, perf, vids, mem) in enumerate(official, 1)
        ],
    )
    write_csv(
        os.path.join(args.out, "ranking_by_member.csv"),
        ["member", "rank_in_member", "song", "artist", "performances"],
        member_rows,
    )

    lines = [
        "# ミリプロ 2026 歌唱楽曲ランキング（暫定）",
        "",
        f"- 集計日時: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "- 対象: タレントチャンネル（公式・公式切り抜きチャンネルは除外）",
        "- 集計条件: 抽出信頼度0.5以上・クイズ動画除外",
        f"- 登録楽曲数: {len(overall)} / 歌唱イベント: {sum(r[4] for r in overall)}",
        f"- 未正規化の歌唱記録: {unnormalized}件",
        "",
        f"## 総合 TOP {min(args.top, len(overall))}",
        "",
        markdown_table(overall[: args.top]),
        "",
        f"## ボカロ曲 TOP {min(args.top, len(vocaloid))}",
        "",
        markdown_table(vocaloid[: args.top], vocaloid=True),
        "",
        f"## ショート・メドレー部門 ボカロ曲 TOP {min(args.top, len(short_vocaloid))}",
        "",
        markdown_table(short_vocaloid[: args.top], vocaloid=True),
        "",
        f"## 公式チャンネル参考 TOP {min(20, len(official))}（タレント集計外）",
        "",
        markdown_table(official[:20]),
        "",
        "## メンバー別 TOP 10",
        "",
    ]
    by_member = {}
    for name, title, artist, perf in members:
        by_member.setdefault(name, []).append((title, artist, perf))
    for name, songs in by_member.items():
        lines.append(f"### {name}")
        lines.append("")
        lines.append("| 順位 | 曲名 | アーティスト | 歌唱回数 |")
        lines.append("|---:|---|---|---:|")
        for i, (title, artist, perf) in enumerate(songs[:10], 1):
            lines.append(f"| {i} | {title} | {artist} | {perf} |")
        lines.append("")

    with open(os.path.join(args.out, "ranking.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    conn.close()
    print(
        f"出力完了: {args.out}/ranking.md, ranking_overall.csv, ranking_vocaloid.csv, "
        "ranking_short_vocaloid.csv, ranking_official.csv, ranking_by_member.csv"
    )
    print(f"曲数{len(overall)} / 歌唱イベント{sum(r[4] for r in overall)}")


if __name__ == "__main__":
    main()
