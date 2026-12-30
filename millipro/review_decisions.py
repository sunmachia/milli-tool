"""手動確認の判定（manual_review_decisions）を扱う共通処理。"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS manual_review_decisions (
    video_id TEXT PRIMARY KEY,
    decision TEXT NOT NULL,
    raw_decision TEXT,
    memo TEXT,
    round TEXT,
    source_file TEXT,
    reviewed_at TEXT NOT NULL
);
"""


def ensure_table(conn):
    conn.execute(SCHEMA)


def table_exists(conn):
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' "
            "AND name = 'manual_review_decisions'"
        ).fetchone()
        is not None
    )


def load_decisions(conn):
    """video_id -> decision の辞書を返す。テーブル未作成なら空。"""
    if not table_exists(conn):
        return {}
    return {
        video_id: decision
        for video_id, decision in conn.execute(
            "SELECT video_id, decision FROM manual_review_decisions"
        )
    }


def load_not_singing(conn):
    """手動で「歌唱なし」と判定された video_id の集合を返す。"""
    if not table_exists(conn):
        return set()
    return {
        row[0]
        for row in conn.execute(
            "SELECT video_id FROM manual_review_decisions "
            "WHERE decision = 'not_singing'"
        )
    }


def load_reviewed(conn):
    """手動確認が完了した（歌唱あり・歌唱なし）video_id の集合を返す。"""
    if not table_exists(conn):
        return set()
    return {
        row[0]
        for row in conn.execute(
            "SELECT video_id FROM manual_review_decisions "
            "WHERE decision IN ('singing', 'not_singing')"
        )
    }


def load_singing(conn):
    """手動で「歌唱あり」と判定された video_id の集合を返す。"""
    if not table_exists(conn):
        return set()
    return {
        row[0]
        for row in conn.execute(
            "SELECT video_id FROM manual_review_decisions "
            "WHERE decision = 'singing'"
        )
    }
