"""外部セトリ（noteまとめ記事・うたわくポータル）をDBへ取り込む。

通常は --dry-run で照合結果だけを表示し、--apply で外部セトリテーブルと
song_mentions / songs / song_aliases / song_extractions を更新する。
すべての更新は1トランザクション内で行い、dry-runではROLLBACKする。
"""

import argparse
import difflib
import glob
import json
import os
import re
import sqlite3
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "milli.db")
NOTES_PATH = os.path.join(BASE_DIR, "data", "external", "notes", "external_setlists.json")
PORTAL_DIR = os.path.join(BASE_DIR, "data", "external", "portal", "details")
PORTAL_INDEX = os.path.join(BASE_DIR, "data", "external", "portal", "index.json")

CIRCLED = "①-⑳㉑-㉟㊱-㊿"
DASH_TRANS = str.maketrans({"〜": "ー", "～": "ー", "~": "ー"})
PUNCT_RE = re.compile(
    r"[\s\u3000!-/:-@\[-`{-~、。・「」『』【】（）()〈〉《》〔〕［］｛｝"
    r"~〜～♡♥☆★…‥♪♯♭#＃＆&×*+=→←↑↓]"
)
BRACKET_RE = re.compile(r"[（(\[【][^）)\]】]*[）)\]】]")
LEAD_BRACKET_RE = re.compile(r"^\s*[（(\[【][^）)\]】]*[）)\]】]\s*")
TRAIL_BRACKET_RE = re.compile(r"\s*[（(\[【][^）)\]】]*[）)\]】]\s*$")
# feat.ちゃんみな / feat.可不 のように空白なしで日本語が続く場合も除去する
FEAT_RE = re.compile(r"(?i)\s*(?:featuring|feat\.?|ft\.?|with)(?=\s|$|[^\x00-\x7F]).*$")
TRAIL_NOTE_RE = re.compile(r"\s*※.*$")
TRAIL_NUM_RE = re.compile(r"\s*[①-⑳㉑-㉟㊱-㊿]+\s*(?:[+-]\s*\d+)?\s*$")
PLUS_MINUS_RE = re.compile(r"\s*[+-]\s*\d+\s*$")
TRAIL_ANNOT_RE = re.compile(
    r"(?:\s*[（(][^）)]*(?:リク|アンコール|encore|新曲|チャレンジ|バラード|アカペラ|"
    r"ハモリ|キー|[+-]\s*\d+|ver\.?|ショート|ワンコーラス|サビ|弾き語り)[^）)]*[）)])+\s*$",
    re.I,
)
ARTIST_TAIL_RE = re.compile(
    r"\s*(?:[①-⑳㉑-㉟㊱-㊿]+|[+-]\s*\d+|（リク）|\(リク\)|"
    r"登録者\s*\d+\s*万人達成[！!]?|.*?歌唱後.*?達成[！!]?)\s*$"
)
NON_SONG_RE = re.compile(
    r"(?:アナウンス|告知|達成|わかんない|ミュージックバー|シーン|目次|"
    r"耐久|挨拶|お知らせ|おすすめ|おまけ|スキット|雑談|トーク|"
    r"乾杯|始まります|終わります|ありがとう)"
)
# 曲名として登録しない外部アイテム（外部の演出・告知など）
IGNORE_EXACT = {
    "☆20万人達成！☆",
    "☆25万人達成！☆",
    "☆28万人達成！☆",
    "☆アナウンス☆",
    "☁️アナウンス🔧",
    "☁️告知①（グッズ）🔧",
    "☁️告知②（歌みた）🔧",
    "☁️重大告知（オリ曲制作決定）🔧",
    "番外編 わかんないツクリちゃん",
    "ミュージックバーにて勇気を振り絞り飛び入り参加するシーン",
}

# 外部表記・亜種を既存DB曲へ寄せる手動マップ（曲名キー -> song_id）
# 値は title_key() 後の文字列で引く。raw文字列そのものの特殊マップは下の RAW_TITLE_MAP。
MANUAL_TITLE_TITLES = {
    "かわいく歌うウタカタララバイ": 527,
    "突然の子守歌歌枠 もののけ姫(うろ覚え鼻歌ver)": 472,
    "竃門炭次郎のうた": 1169,
}
RAW_TITLE_MAP = {
    "/": 45,
}

# 新曲追加候補（外部にのみ出現しDB未登録の曲）
NEW_SONGS = [
    {"title": "10月無口な君を忘れる", "artist": "あたらよ", "is_vocaloid": 0, "producer": None},
    {"title": "All Alone With You", "artist": "EGOIST", "is_vocaloid": 0, "producer": None},
    {"title": "BRAIN", "artist": "Kanaria", "is_vocaloid": 1, "producer": "Kanaria"},
    {"title": "GIRAFFE BLUES(ハミングショートver)", "artist": "ワルキューレ", "is_vocaloid": 0, "producer": None},
    {"title": "Here", "artist": "JUNNA", "is_vocaloid": 0, "producer": None},
    {"title": "LADY", "artist": "米津玄師", "is_vocaloid": 0, "producer": None},
    {"title": "U", "artist": "millennium parade × Belle", "is_vocaloid": 0, "producer": None},
    {"title": "look at the sea", "artist": "おいしくるメロンパン", "is_vocaloid": 0, "producer": None},
    {"title": "いいんですか？", "artist": "RADWIMPS", "is_vocaloid": 0, "producer": None},
    {"title": "きらきら星", "artist": "童謡", "is_vocaloid": 0, "producer": None},
    {"title": "きらきら星(English ver.)", "artist": "フランス民謡", "is_vocaloid": 0, "producer": None},
    {"title": "みんな空の下", "artist": "絢香", "is_vocaloid": 0, "producer": None},
    {"title": "アタシは問題作", "artist": "Ado", "is_vocaloid": 0, "producer": None},
    {"title": "キケンナアソビ", "artist": "クリープハイプ", "is_vocaloid": 0, "producer": None},
    {"title": "ゲラゲラポーのうた", "artist": "キング・クリームソーダ", "is_vocaloid": 0, "producer": None},
    {"title": "シンクロサイクロトロン・スピリチュアライザー。", "artist": "砂粒", "is_vocaloid": 1, "producer": "砂粒"},
    {"title": "メロンパンのうた", "artist": "ゆっぴ", "is_vocaloid": 0, "producer": None},
    {"title": "ルル", "artist": "Ado", "is_vocaloid": 0, "producer": None},
    {"title": "ルーム No.4", "artist": "すりぃ", "is_vocaloid": 1, "producer": "すりぃ"},
    {"title": "人生は夢だらけ", "artist": "椎名林檎", "is_vocaloid": 0, "producer": None},
    {"title": "偏食", "artist": "香椎モイミ", "is_vocaloid": 1, "producer": "香椎モイミ"},
    {"title": "愛してるって？", "artist": "HoneyWorks", "is_vocaloid": 0, "producer": None},
    {"title": "魔笛", "artist": "モーツァルト", "is_vocaloid": 0, "producer": None},
    {"title": "ALONES", "artist": "Aqua Timez", "is_vocaloid": 0, "producer": None},
    {"title": "英雄 運命の詩", "artist": "EGOIST", "is_vocaloid": 0, "producer": None},
    {"title": "過去に囚われている", "artist": "ツユ", "is_vocaloid": 0, "producer": None},
    {"title": "アサガオの散る頃に", "artist": "じっぷす", "is_vocaloid": 1, "producer": "じっぷす"},
    {"title": "ハングリーモンスター", "artist": "TOKOTOKO(西沢さんP)", "is_vocaloid": 1, "producer": "TOKOTOKO(西沢さんP)"},
    {"title": "終焉逃避行", "artist": "柊マグネタイト", "is_vocaloid": 1, "producer": "柊マグネタイト"},
]

# 低確信度mentionのうち、ノイズとして削除するもの
NOISE_MENTION_IDS = [1606, 1631, 2637, 2638, 5392, 5529, 4]
# 低確信度mentionのうち、実歌唱として保持し信頼度を引き上げるもの
KEPT_SINGING_MENTION_IDS = [
    5, 3419, 3420, 3421, 5428, 5654, 5655, 5663, 5680, 5681,
    5810, 5875, 5876, 5883, 5894, 5911, 5912, 5913, 5914, 5915,
    5916, 5921, 5922,
]

# 既存曲統合（旧 -> 新）
SONG_MERGES = [
    (26, 770),    # モニタリングBFR -> モニタリング (Best Friend Remix)
    (38, 1023),   # 愛♡スクリーム！ -> 愛♡スクリ～ム！
    (132, 709),   # Fly-day Chinatown -> フライディ・チャイナタウン
    (232, 187),   # ROSER -> LOSER
    (263, 1153),  # Stay With Me -> 真夜中のドア〜Stay With Me
    (337, 323),   # secret base ～ -> 〜
    (372, 373),   # おジャ魔女どれみ -> おジャ魔女カーニバル!!
    (499, 707),   # アカペラフォニイ -> フォニイ
    (829, 828),   # 不可抗力 -> 不可幸力
    (885, 1167),  # 創造フォレスト -> 空想フォレスト
]

# プロポーズ（内緒のピアス）へ付け替えるmention（プロポーズ（なとり）とは別曲）
PROPOSE_REASSIGN = [
    (1574, "Gri9NeXDsNE"),
    (4760, "x0Avn4-e-jI"),
    (3065, "xYAgCeSyo2Q"),
    (5056, "N6iEdW5cpzk"),
    (2755, "2jncCddGdnk"),
    (5528, "o3cikMbq5P0"),
]


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def nfkc(s):
    return unicodedata.normalize("NFKC", s or "")


def title_key(s, strip_brackets=False, strip_feat=True):
    t = nfkc(s).casefold().translate(DASH_TRANS)
    if strip_feat:
        t = FEAT_RE.sub("", t)
    if strip_brackets:
        t = BRACKET_RE.sub("", t)
    t = PUNCT_RE.sub("", t)
    return t


MANUAL_TITLE_MAP = {title_key(k): v for k, v in MANUAL_TITLE_TITLES.items()}
NEW_SONG_BY_KEY = defaultdict(list)
for _entry in NEW_SONGS:
    NEW_SONG_BY_KEY[title_key(_entry["title"])].append(_entry)


def artist_key(s):
    t = nfkc(s).casefold()
    t = FEAT_RE.sub("", t)
    t = BRACKET_RE.sub("", t)
    t = PUNCT_RE.sub("", t)
    return t


def artists_compatible(ext_artist, *candidate_artists):
    ea = artist_key(ext_artist)
    if not ea:
        return True
    for cand in candidate_artists:
        da = artist_key(cand)
        if not da:
            continue
        if ea == da or ea in da or da in ea:
            return True
        if len(ea) >= 3 and len(da) >= 3:
            if difflib.SequenceMatcher(None, ea, da).ratio() >= 0.72:
                return True
    return False


def clean_artist_loose(s):
    t = nfkc(s).strip()
    t = TRAIL_NOTE_RE.sub("", t).strip()
    while True:
        t2 = ARTIST_TAIL_RE.sub("", t).strip()
        if t2 == t:
            break
        t = t2
    return t


def split_note_song(raw):
    """noteの '曲名 / アーティスト' を (title, artist) に分ける。"""
    t = nfkc(raw).strip()
    # 注記トークンを先に落とす
    t = re.sub(r"\s*[①-⑳㉑-㉟㊱-㊿]+\s*(?:[+-]\s*\d+)?\s*$", "", t)
    if t == "/" or t.startswith("/ "):
        # 曲名が '/' の曲（例: '/ x0o0x'）
        title, artist = "/", t[1:].strip(" 　")
    elif " / " in t:
        title, artist = t.split(" / ", 1)
    elif "／" in t and " " not in t:
        # 全角スラッシュのみ（曲名内スラッシュの可能性が高い）なら分割しない
        title, artist = t, ""
    elif "/" in t:
        title, artist = t.rsplit("/", 1)
    else:
        title, artist = t, ""
    title = title.strip(" 　")
    artist = clean_artist_loose(artist.strip(" 　"))
    return title, artist


def strip_annotations(title):
    t = nfkc(title).strip()
    t = LEAD_BRACKET_RE.sub("", t)
    t = TRAIL_ANNOT_RE.sub("", t)
    t = TRAIL_BRACKET_RE.sub("", t)
    t = re.sub(r"\s*[①-⑳㉑-㉟㊱-㊿]+\s*$", "", t)
    t = re.sub(r"\s*[+-]\s*\d+\s*$", "", t)
    return t.strip(" 　")


def title_similarity(a, b):
    ka, kb = title_key(a), title_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    short, long_ = (ka, kb) if len(ka) <= len(kb) else (kb, ka)
    contained = len(short) >= 2 and short in long_
    if contained and len(short) >= 3:
        return 0.82 + 0.12 * (len(short) / len(long_))
    r = difflib.SequenceMatcher(None, ka, kb).ratio()
    k2a = title_key(a, strip_brackets=True)
    k2b = title_key(b, strip_brackets=True)
    if k2a and k2b:
        if k2a == k2b:
            return max(r, 0.95)
        r = max(r, difflib.SequenceMatcher(None, k2a, k2b).ratio())
    if contained and len(short) == 2:
        r = max(r, 0.80)
    return r


def artist_similarity(a, b):
    ka, kb = artist_key(a), artist_key(b)
    if not ka or not kb:
        return 0.5
    if ka == kb:
        return 1.0
    if ka in kb or kb in ka:
        return 0.95
    return difflib.SequenceMatcher(None, ka, kb).ratio()


class SongIndex:
    def __init__(self, conn):
        self.songs = {}
        for sid, title, artist, is_voc, producer in conn.execute(
            "SELECT song_id, canonical_title, canonical_artist, is_vocaloid, vocaloid_producer FROM songs"
        ):
            self.songs[sid] = {
                "title": title,
                "artist": artist,
                "is_vocaloid": is_voc,
                "producer": producer,
            }
        self.aliases = defaultdict(list)
        self.alias_artists = defaultdict(list)
        for sid, raw_title, raw_artist in conn.execute(
            "SELECT song_id, raw_title, raw_artist FROM song_aliases"
        ):
            self.aliases[sid].append((raw_title, raw_artist))
            if raw_artist:
                self.alias_artists[sid].append(raw_artist)
        self.counts = {
            sid: n
            for sid, n in conn.execute(
                "SELECT song_id, COUNT(*) FROM song_mentions WHERE song_id IS NOT NULL GROUP BY song_id"
            )
        }
        # key -> {sid: priority} : 小さいほど優先（canonical=0, alias=1）
        self.exact = defaultdict(dict)
        self.noparen = defaultdict(dict)
        for sid, info in self.songs.items():
            self._add_keys(info["title"], sid, 0)
            for raw_title, _ in self.aliases.get(sid, []):
                self._add_keys(raw_title, sid, 1)
        self._fuzzy_cache = {}

    def _add_keys(self, title, sid, prio):
        k = title_key(title)
        if k:
            self._setmin(self.exact[k], sid, prio)
        k2 = title_key(title, strip_brackets=True)
        if k2:
            self._setmin(self.noparen[k2], sid, prio)

    @staticmethod
    def _setmin(d, sid, prio):
        if sid not in d or prio < d[sid]:
            d[sid] = prio

    def add_song(self, sid, title, artist, is_voc, producer):
        self.songs[sid] = {
            "title": title,
            "artist": artist,
            "is_vocaloid": is_voc,
            "producer": producer,
        }
        self.counts[sid] = 0
        self._add_keys(title, sid, 0)
        self._fuzzy_cache.clear()

    def add_alias(self, sid, raw_title, raw_artist):
        self.aliases[sid].append((raw_title, raw_artist))
        if raw_artist:
            self.alias_artists[sid].append(raw_artist)
        self._add_keys(raw_title, sid, 1)
        self._fuzzy_cache.clear()

    def artist_compatible(self, sid, ext_artist):
        info = self.songs[sid]
        return artists_compatible(
            ext_artist,
            info["artist"],
            info["producer"],
            *self.alias_artists.get(sid, []),
        )

    def pick_candidate(self, mapping, ext_title, ext_artist, allow_artist_mismatch=False):
        k = title_key(ext_title)
        cands = mapping.get(k)
        if not cands:
            return None, None
        ids = list(cands.keys())
        compat = [sid for sid in ids if self.artist_compatible(sid, ext_artist)]
        if compat:
            pool = compat
            method = "title+artist"
        elif allow_artist_mismatch and len(ids) == 1:
            pool = ids
            method = "title-only-single"
        else:
            return None, None
        # canonical優先、曲数多い順
        pool.sort(key=lambda sid: (mapping[k][sid], -self.counts.get(sid, 0), sid))
        return pool[0], method

    def match(self, ext_title, ext_artist):
        """(song_id, method, detail) を返す。"""
        et = (ext_title or "").strip()
        ea = (ext_artist or "").strip()
        if not et:
            return None, "empty", ""
        raw_sid = RAW_TITLE_MAP.get(et)
        if raw_sid is not None:
            return raw_sid, "manual", ""
        # 0. 完全一致 (canonical/alias, 括弧あり)
        sid, how = self.pick_candidate(self.exact, et, ea)
        if sid:
            return sid, "exact", how
        # 1. 前後注記を落として完全一致
        cleaned = strip_annotations(et)
        if cleaned and cleaned != et:
            sid, how = self.pick_candidate(self.exact, cleaned, ea)
            if sid:
                return sid, "stripped", how
        # 2. 括弧を除去して一致
        sid, how = self.pick_candidate(self.noparen, et, ea)
        if sid:
            return sid, "noparen", how
        if cleaned and cleaned != et:
            sid, how = self.pick_candidate(self.noparen, cleaned, ea)
            if sid:
                return sid, "stripped-noparen", how
        # 3. 手動マップ
        for probe in (et, cleaned):
            mk = title_key(probe)
            if mk in MANUAL_TITLE_MAP:
                return int(MANUAL_TITLE_MAP[mk]), "manual", ""
        # 4. 曲名・アーティストを単独で落として一致（アーティスト側にタイトルが混ざるケース等）
        for probe in (et, cleaned):
            k = title_key(probe)
            if not k:
                continue
            sid, how = self.pick_candidate(
                self.exact, probe, ea, allow_artist_mismatch=True
            )
            if sid:
                return sid, "exact-single", how
        # 5. あいまい一致
        key = (title_key(et), artist_key(ea))
        if key in self._fuzzy_cache:
            return self._fuzzy_cache[key]
        probe_keys = {title_key(v) for v in (et, cleaned) if title_key(v)}
        best = []
        for pand in (
            probe_keys,
            {title_key(v, strip_brackets=True) for v in (et, cleaned) if title_key(v)},
        ):
            for k in pand:
                if len(k) < 2:
                    continue
                for dbk, cands in self.exact.items():
                    if abs(len(dbk) - len(k)) > max(4, len(k) // 3):
                        continue
                    r = difflib.SequenceMatcher(None, k, dbk).ratio()
                    if r < 0.72:
                        continue
                    for sid in cands:
                        if not self.artist_compatible(sid, ea):
                            if len(cands) > 1 or r < 0.9:
                                continue
                        best.append((r, sid))
        if not best:
            for k in {
                title_key(v, strip_brackets=True) for v in (et, cleaned) if title_key(v)
            }:
                if len(k) < 2:
                    continue
                for dbk, cands in self.noparen.items():
                    if abs(len(dbk) - len(k)) > max(4, len(k) // 3):
                        continue
                    r = difflib.SequenceMatcher(None, k, dbk).ratio()
                    if r < 0.72:
                        continue
                    for sid in cands:
                        if not self.artist_compatible(sid, ea):
                            if len(cands) > 1 or r < 0.9:
                                continue
                        best.append((r, sid))
        if best:
            best.sort(
                key=lambda x: (
                    -x[0],
                    self.exact.get(title_key(et), {}).get(x[1], 9),
                    -self.counts.get(x[1], 0),
                    x[1],
                )
            )
            r, sid = best[0]
            if r >= 0.78:
                self._fuzzy_cache[key] = (sid, "fuzzy", f"{r:.2f}")
                return sid, "fuzzy", f"{r:.2f}"
        self._fuzzy_cache[key] = (None, "unresolved", "")
        return None, "unresolved", ""


def find_new_song_entry(raw_title, raw_artist):
    probes = []
    for v in (raw_title, strip_annotations(raw_title)):
        k = title_key(v)
        if k and k not in probes:
            probes.append(k)
    for k in probes:
        for entry in NEW_SONG_BY_KEY.get(k, []):
            if artists_compatible(
                raw_artist, entry["artist"], entry["producer"]
            ):
                return entry
    return None


def is_non_song(raw_title, raw_artist=""):
    t = (raw_title or "").strip()
    if t in IGNORE_EXACT:
        return True
    if NON_SONG_RE.search(t) and not raw_artist:
        return True
    if t.startswith("☁️") or t.startswith("☆") and "達成" in t:
        return True
    return False


def load_db_videos(conn):
    vids = {}
    for row in conn.execute(
        """SELECT v.video_id, v.title, v.published_at, ch.name, ch.kind,
                  COALESCE(cl.is_singing, 0), COALESCE(cl.content_type, ''),
                  COALESCE(cl.confidence, 0)
           FROM videos v
           JOIN channels ch ON ch.channel_id = v.channel_id
           LEFT JOIN video_classifications cl ON cl.video_id = v.video_id"""
    ):
        vids[row[0]] = {
            "title": row[1],
            "published_at": row[2],
            "channel": row[3],
            "kind": row[4],
            "is_singing": row[5],
            "content_type": row[6],
            "confidence": row[7],
        }
    return vids


def load_existing_mentions(conn):
    by_video = defaultdict(list)
    for row in conn.execute(
        """SELECT id, video_id, song_id, title, artist, timestamp_sec, confidence, source, evidence
           FROM song_mentions ORDER BY id"""
    ):
        by_video[row[1]].append(
            {
                "id": row[0],
                "song_id": row[2],
                "title": row[3],
                "artist": row[4],
                "timestamp_sec": row[5],
                "confidence": row[6],
                "source": row[7],
                "evidence": row[8],
            }
        )
    return by_video


def parse_note_date(heading):
    m = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})", (heading or "").strip())
    if not m:
        return None
    return f"{int(m.group(1)):04d}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"


def strip_note_date(heading):
    return re.sub(
        r"^\d{4}/\d{1,2}/\d{1,2}[\s\u3000]*", "", (heading or "").strip()
    )


def collect_external_items(notes_path=NOTES_PATH, portal_dir=PORTAL_DIR, index_path=PORTAL_INDEX):
    """video_id ごとに外部セトリ項目とソースメタデータを集める。"""
    videos = defaultdict(
        lambda: {"sources": set(), "source_meta": {}, "items": []}
    )
    # note
    if os.path.exists(notes_path):
        data = json.load(open(notes_path, encoding="utf-8"))
        for channel, payload in data.items():
            url = payload.get("url")
            for vid, entry in payload.get("videos", {}).items():
                v = videos[vid]
                v["sources"].add("note")
                heading = entry.get("heading", "")
                v["source_meta"]["note"] = {
                    "url": url,
                    "title": strip_note_date(heading) or heading,
                    "date": parse_note_date(heading),
                    "member": channel,
                }
                for pos, s in enumerate(entry.get("songs", []), 1):
                    title, artist = split_note_song(s.get("raw_text", ""))
                    v["items"].append(
                        {
                            "source": "note",
                            "source_url": url,
                            "position": pos,
                            "raw_title": title,
                            "raw_artist": artist,
                            "raw_text": s.get("raw_text", ""),
                            "timestamp_sec": s.get("timestamp_sec"),
                        }
                    )
    # portal details
    index_meta = {}
    if os.path.exists(index_path):
        for x in json.load(open(index_path, encoding="utf-8")):
            index_meta[x["video_id"]] = x
    portal_files = sorted(glob.glob(os.path.join(portal_dir, "*.json")))
    for f in portal_files:
        d = json.load(open(f, encoding="utf-8"))
        vid = d["video_id"]
        v = videos[vid]
        v["sources"].add("portal")
        meta = index_meta.get(vid) or {
            "date": d.get("index_date") or d.get("date"),
            "member": d.get("index_member"),
            "title": d.get("index_title") or d.get("page_title"),
            "detail_url": d.get("detail_url"),
        }
        v["source_meta"]["portal"] = {
            "url": d.get("detail_url") or meta.get("detail_url"),
            "title": meta.get("title") or d.get("index_title"),
            "date": meta.get("date") or d.get("date"),
            "member": meta.get("member") or d.get("index_member"),
        }
        for s in d.get("songs", []):
            v["items"].append(
                {
                    "source": "portal",
                    "source_url": d.get("detail_url"),
                    "position": s.get("position"),
                    "raw_title": s.get("raw_title", ""),
                    "raw_artist": s.get("raw_artist", ""),
                    "raw_text": "",
                    "timestamp_sec": s.get("timestamp_sec"),
                }
            )
    return videos


def init_external_tables(conn):
    # executescript は暗黙 COMMIT するため execute で1文ずつ作成する
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS external_setlists (
            video_id TEXT NOT NULL,
            source TEXT NOT NULL,
            source_url TEXT,
            external_title TEXT,
            external_date TEXT,
            member TEXT,
            external_song_count INTEGER NOT NULL DEFAULT 0,
            matched_count INTEGER NOT NULL DEFAULT 0,
            missing_added INTEGER NOT NULL DEFAULT 0,
            conflict_count INTEGER NOT NULL DEFAULT 0,
            verified INTEGER NOT NULL DEFAULT 0,
            verified_at TEXT,
            note TEXT,
            PRIMARY KEY (video_id, source)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS external_songs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id TEXT NOT NULL,
            source TEXT NOT NULL,
            source_url TEXT,
            position INTEGER,
            raw_title TEXT,
            raw_artist TEXT,
            timestamp_sec INTEGER,
            matched_song_id INTEGER,
            match_method TEXT,
            import_status TEXT NOT NULL,
            detail TEXT,
            fetched_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_external_songs_video ON external_songs(video_id)"
    )


def apply_metadata_fixes(conn):
    """外部照合前に確定済みのメタデータ修正・曲統合・低確信度mention整理を行う。"""
    stats = defaultdict(int)
    created_at = now_iso()

    def song_exists(sid):
        return conn.execute("SELECT 1 FROM songs WHERE song_id = ?", (sid,)).fetchone() is not None

    def ensure_alias(sid, raw_title, raw_artist, overwrite=False):
        raw_artist = raw_artist or ""
        row = conn.execute(
            "SELECT song_id FROM song_aliases WHERE raw_title = ? AND raw_artist = ?",
            (raw_title, raw_artist),
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO song_aliases (raw_title, raw_artist, song_id, created_at) VALUES (?, ?, ?, ?)",
                (raw_title, raw_artist, sid, created_at),
            )
            stats["aliases_added"] += 1
        elif row[0] != sid and overwrite:
            conn.execute(
                "UPDATE song_aliases SET song_id = ? WHERE raw_title = ? AND raw_artist = ?",
                (sid, raw_title, raw_artist),
            )
            stats["aliases_moved"] += 1

    # sid728: 内緒のピアス -> プロポーズ（内緒のピアス / ボカロ）
    if song_exists(728):
        conn.execute(
            """UPDATE songs
               SET canonical_title = 'プロポーズ', canonical_artist = '内緒のピアス',
                   is_vocaloid = 1, vocaloid_producer = '内緒のピアス'
               WHERE song_id = 728""",
            (),
        )
    # sid727 にある NFD の プロポーズ/可不 を sid728 へ移す
    for raw_title, raw_artist in conn.execute(
        "SELECT raw_title, raw_artist FROM song_aliases WHERE song_id = 727"
    ).fetchall():
        if unicodedata.normalize("NFC", raw_title or "") == "プロポーズ" and raw_artist == "可不":
            conn.execute(
                "UPDATE song_aliases SET song_id = 728 WHERE raw_title = ? AND raw_artist = ?",
                (raw_title, raw_artist),
            )
            stats["aliases_moved"] += 1
    for rt, ra in [
        ("プロポーズ", "可不"),
        ("プロポーズ", "内緒のピアス feat. 可不"),
        ("プロポーズ", "内緒のピアス feat.可不"),
    ]:
        ensure_alias(728, rt, ra, overwrite=True)

    # プロポーズ（内緒のピアス）mention付け替え
    for mid, vid in PROPOSE_REASSIGN:
        cur = conn.execute(
            "UPDATE song_mentions SET song_id = 728 WHERE id = ? AND video_id = ? AND song_id != 728",
            (mid, vid),
        )
        stats["mentions_reassigned"] += cur.rowcount

    # 0_6aKS8F718 の誤割当修正
    for mid, vid, sid in [
        (4433, "0_6aKS8F718", 1015),
        (4434, "0_6aKS8F718", 176),
    ]:
        cur = conn.execute(
            "UPDATE song_mentions SET song_id = ? WHERE id = ? AND video_id = ? AND song_id != ?",
            (sid, mid, vid, sid),
        )
        stats["mentions_reassigned"] += cur.rowcount
    ensure_alias(1015, "love trial", "", overwrite=True)
    conn.execute(
        "UPDATE song_aliases SET song_id = 1015 WHERE raw_title = 'love trial' AND raw_artist = '' AND song_id != 1015"
    )

    # 曲統合
    for old_sid, new_sid in SONG_MERGES:
        if old_sid == new_sid or not song_exists(old_sid):
            continue
        if not song_exists(new_sid):
            raise RuntimeError(f"merge target song_id={new_sid} not found (old={old_sid})")
        conn.execute("UPDATE song_mentions SET song_id = ? WHERE song_id = ?", (new_sid, old_sid))
        conn.execute("UPDATE song_aliases SET song_id = ? WHERE song_id = ?", (new_sid, old_sid))
        conn.execute("DELETE FROM songs WHERE song_id = ?", (old_sid,))
        stats["songs_merged"] += 1

    # 統合後の個別補正
    if song_exists(709):
        conn.execute("UPDATE songs SET canonical_artist = '泰葉' WHERE song_id = 709")
    ensure_alias(1167, "想像フォレスト", "じん", overwrite=True)
    if song_exists(957):
        conn.execute("UPDATE songs SET canonical_title = '奈落の花' WHERE song_id = 957")
    if song_exists(361):
        conn.execute("UPDATE songs SET canonical_artist = '小廻こま' WHERE song_id = 361")

    # 低確信度mention: ノイズ削除
    for mid in NOISE_MENTION_IDS:
        cur = conn.execute("DELETE FROM song_mentions WHERE id = ?", (mid,))
        stats["noise_deleted"] += cur.rowcount
    # 低確信度mention: 実歌唱として保持し信頼度を引き上げ
    for mid in KEPT_SINGING_MENTION_IDS:
        cur = conn.execute(
            "UPDATE song_mentions SET confidence = 0.75 WHERE id = ? AND confidence < 0.75",
            (mid,),
        )
        stats["confidence_raised_kept"] += cur.rowcount
    return stats


def make_cluster(items):
    return {"items": list(items)}


def pair_cluster_items(items):
    """note/portal の曲項目を同一パフォーマンスごとにクラスタリングする。"""
    by_source = defaultdict(list)
    for item in items:
        by_source[item["source"]].append(item)
    sources = list(by_source.keys())

    clusters = []
    paired_items = set()
    if "note" in by_source and "portal" in by_source:
        notes = by_source["note"]
        portals = by_source["portal"]
        candidates = []
        for ni, n in enumerate(notes):
            for pi, p in enumerate(portals):
                ts = title_similarity(n["raw_title"], p["raw_title"])
                asim = artist_similarity(n["raw_artist"], p["raw_artist"])
                if ts < 0.60:
                    continue
                if asim < 0.35 and ts < 0.95:
                    continue
                nt, pt = n.get("timestamp_sec"), p.get("timestamp_sec")
                if nt is not None and pt is not None:
                    diff = abs(nt - pt)
                    if diff <= 3:
                        ts_prox = 1.0
                    elif diff <= 10:
                        ts_prox = 0.8
                    elif diff <= 30:
                        ts_prox = 0.5
                    elif diff <= 60:
                        ts_prox = 0.25
                    else:
                        ts_prox = 0.0
                else:
                    diff = None
                    ts_prox = 0.5
                # 短い曲名の包含一致は誤ペアを避けるため時刻近傍も求める
                if ts < 0.72:
                    if diff is None or diff > 10:
                        continue
                # タイトル一致が弱くアーティストも不一致なら不可
                if ts < 0.75 and asim < 0.7:
                    continue
                # 同一曲の複数回に備え、時刻近傍を強く評価
                score = ts * 4.0 + asim * 2.0 + ts_prox * 3.0
                candidates.append((score, diff if diff is not None else 10**9, ni, pi))
        candidates.sort(key=lambda x: (-x[0], x[1], x[2], x[3]))
        paired_n, paired_p = set(), set()
        for score, diff, ni, pi in candidates:
            if ni in paired_n or pi in paired_p:
                continue
            paired_n.add(ni)
            paired_p.add(pi)
            paired_items.add(id(notes[ni]))
            paired_items.add(id(portals[pi]))
            clusters.append(make_cluster([portals[pi], notes[ni]]))
        for ni, n in enumerate(notes):
            if ni not in paired_n:
                clusters.append(make_cluster([n]))
        for pi, p in enumerate(portals):
            if pi not in paired_p:
                clusters.append(make_cluster([p]))
    else:
        for item in items:
            clusters.append(make_cluster([item]))
    return clusters


def cluster_sources(cluster):
    return {it["source"] for it in cluster["items"]}


def cluster_timestamp(cluster):
    """ポータル優先で代表タイムスタンプを返す。"""
    for src in ("portal", "note"):
        for it in cluster["items"]:
            if it["source"] == src and it.get("timestamp_sec") is not None:
                return it["timestamp_sec"]
    return None


def cluster_evidence(cluster):
    parts = []
    for it in sorted(
        cluster["items"],
        key=lambda x: (0 if x["source"] == "portal" else 1, x.get("position") or 0),
    ):
        raw = it.get("raw_text") or f'{it["raw_title"]} / {it.get("raw_artist") or ""}'.strip()
        parts.append(
            f'{it["source"]}: {raw} @{it.get("timestamp_sec")}s ({it.get("source_url")})'
        )
    return " | ".join(parts)


def resolve_item(item, index, conn, existing_mentions, new_song_sids):
    """1つの外部項目を曲IDへ解決する。"""
    rt = item.get("raw_title", "")
    ra = item.get("raw_artist", "")
    entry = find_new_song_entry(rt, ra)
    sid = method = detail = None
    if entry is not None:
        # 新曲候補は既存曲へのファジー一致より優先する
        # （例: きらきら星(English ver.) が きらきら星 に吸収されないように）
        key = (entry["title"], entry["artist"])
        sid = new_song_sids.get(key)
        if sid is None:
            row = conn.execute(
                "SELECT song_id FROM songs WHERE canonical_title = ? AND canonical_artist = ?",
                (entry["title"], entry["artist"]),
            ).fetchone()
            if row is not None:
                sid = row[0]
            else:
                cur = conn.execute(
                    """INSERT INTO songs
                       (canonical_title, canonical_artist, is_vocaloid, vocaloid_producer, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        entry["title"],
                        entry["artist"],
                        int(entry["is_vocaloid"]),
                        entry["producer"],
                        now_iso(),
                    ),
                )
                sid = cur.lastrowid
                index.add_song(
                    sid,
                    entry["title"],
                    entry["artist"],
                    int(entry["is_vocaloid"]),
                    entry["producer"],
                )
            new_song_sids[key] = sid
        method = "new-song"
        detail = f"{entry['title']} / {entry['artist']}"
    else:
        sid, method, detail = index.match(rt, ra)
    if sid is None:
        ts = item.get("timestamp_sec")
        cand = None
        if ts is not None:
            for m in existing_mentions:
                if m["timestamp_sec"] is None:
                    continue
                dt = abs(m["timestamp_sec"] - ts)
                if dt <= 2 and (cand is None or dt < cand[0]):
                    cand = (dt, m)
            if cand is not None:
                m = cand[1]
                sid = m["song_id"]
                method = "timestamp"
                detail = f"existing_id={m['id']} existing_title={m['title']}"
    return {
        "sid": sid,
        "method": method,
        "detail": detail,
        "new_song_entry": entry,
    }


def choose_existing_mention(candidates, final_sid, ts):
    """クラスタに対応する既存mentionを1件選ぶ。"""
    same = [m for m in candidates if m["song_id"] == final_sid]
    if same:
        if ts is None:
            same.sort(key=lambda m: (m["timestamp_sec"] is not None, m["id"]))
            return same[0], "matched"
        timed = [m for m in same if m["timestamp_sec"] is not None]
        none_ts = [m for m in same if m["timestamp_sec"] is None]
        if timed:
            timed.sort(key=lambda m: (abs(m["timestamp_sec"] - ts), m["id"]))
            best = timed[0]
            if len(same) == 1 or abs(best["timestamp_sec"] - ts) <= 30:
                return best, "matched"
            if none_ts:
                none_ts.sort(key=lambda m: m["id"])
                return none_ts[0], "matched"
            return None, "missing"
        none_ts.sort(key=lambda m: m["id"])
        return none_ts[0], "matched"
    # 同じ曲IDの既存mentionがない場合は同時刻の既存mentionと競合確認
    if ts is not None:
        best = None
        for m in candidates:
            if m["timestamp_sec"] is None:
                continue
            dt = abs(m["timestamp_sec"] - ts)
            if dt <= 2 and (best is None or dt < best[0]):
                best = (dt, m)
        if best is not None:
            return best[1], "conflict"
    return None, "missing"


def is_song_variant(index, existing_mention, cluster):
    """外部曲と既存mentionが同一楽曲の表記違い（例: アイモ / アイモ～鳥のひと）か判定する。"""
    primary = cluster["items"][cluster["final_idx"]]
    ext_title = primary.get("raw_title", "")
    ext_artist = primary.get("raw_artist", "")
    ex_title = existing_mention.get("title") or ""
    ex_artist = existing_mention.get("artist") or ""
    if not ex_title or not ext_title:
        return False
    if title_similarity(ex_title, ext_title) < 0.8:
        return False
    return artists_compatible(ext_artist, ex_artist)


def assign_existing_mentions(clusters, existing_mentions):
    """曲IDが一致する既存mentionを時刻差の小さいクラスタへ1対1で割り当てる。

    同一曲が複数回歌われる動画で、先頭のクラスタが唯一の既存mentionを
    先取りして後続クラスタが重複追加されるのを防ぐ。
    """
    pairs = []
    for ci, cl in enumerate(clusters):
        final_sid = cl.get("song_id")
        if final_sid is None:
            continue
        ts = cl.get("ts")
        for m in existing_mentions:
            if m["song_id"] != final_sid:
                continue
            mts = m["timestamp_sec"]
            if ts is not None and mts is not None:
                dist = abs(mts - ts)
            elif ts is None and mts is None:
                dist = 0
            elif ts is None:
                dist = 10**6 + mts
            else:
                dist = 10**6
            pairs.append((dist, ci, m["id"], m))
    pairs.sort(key=lambda x: (x[0], x[1], x[2]))
    assigned_clusters, assigned_mentions = set(), set()
    result = {}
    for dist, ci, mid, m in pairs:
        if ci in assigned_clusters or mid in assigned_mentions:
            continue
        assigned_clusters.add(ci)
        assigned_mentions.add(mid)
        result[ci] = m
    return result


def ensure_alias_for_new_song(conn, index, raw_title, raw_artist, sid):
    raw_title = raw_title or ""
    raw_artist = raw_artist or ""
    if not raw_title:
        return
    row = conn.execute(
        "SELECT song_id FROM song_aliases WHERE raw_title = ? AND raw_artist = ?",
        (raw_title, raw_artist),
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO song_aliases (raw_title, raw_artist, song_id, created_at) VALUES (?, ?, ?, ?)",
            (raw_title, raw_artist, sid, now_iso()),
        )
        index.add_alias(sid, raw_title, raw_artist)
    elif row[0] != sid:
        # 新曲作成時に既存別曲のエイリアスを奪わない
        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--apply", action="store_true", help="DBへ反映する（既定はdry-run）")
    parser.add_argument("--notes-only", action="store_true")
    parser.add_argument("--portal-only", action="store_true")
    parser.add_argument("--video", action="append", help="対象video_idを限定（複数指定可）")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    conn = sqlite3.connect(args.db, isolation_level=None)
    conn.execute("BEGIN")
    try:
        init_external_tables(conn)
        fix_stats = apply_metadata_fixes(conn)

        index = SongIndex(conn)
        db_videos = load_db_videos(conn)
        existing = load_existing_mentions(conn)
        ext_videos = collect_external_items()
        if args.notes_only:
            for vid, v in list(ext_videos.items()):
                v["items"] = [x for x in v["items"] if x["source"] == "note"]
                v["sources"] = {"note"} if "note" in v["sources"] else set()
                v["source_meta"] = {
                    k: m for k, m in v["source_meta"].items() if k == "note"
                }
                if not v["sources"]:
                    del ext_videos[vid]
        if args.portal_only:
            for vid, v in list(ext_videos.items()):
                v["items"] = [x for x in v["items"] if x["source"] == "portal"]
                v["sources"] = {"portal"} if "portal" in v["sources"] else set()
                v["source_meta"] = {
                    k: m for k, m in v["source_meta"].items() if k == "portal"
                }
                if not v["sources"]:
                    del ext_videos[vid]
        if args.video:
            wanted = set(args.video)
            ext_videos = {k: v for k, v in ext_videos.items() if k in wanted}

        stats = defaultdict(int)
        stats.update(fix_stats)
        reports = []
        unresolved = defaultdict(list)
        conflicts = []
        missing_videos = []
        new_song_sids = {}
        touched_videos = []
        now = now_iso()

        for vid, v in sorted(ext_videos.items()):
            if vid not in db_videos:
                missing_videos.append(
                    (vid, v.get("source_meta"), len(v.get("items", [])))
                )
                stats["video_not_in_db"] += 1
                continue
            info = db_videos[vid]
            if not info["published_at"].startswith("2026"):
                stats["not_2026"] += 1
                continue
            stats["videos"] += 1
            touched_videos.append(vid)
            item_rows = []
            statuses = defaultdict(int)
            unit_unresolved = 0
            unit_conflicts = 0
            unit_song_items = 0
            rep = {
                "video_id": vid,
                "title": info["title"],
                "channel": info["channel"],
                "sources": sorted(v["sources"]),
                "items": [],
            }

            # 非曲項目と曲項目に分ける
            song_items = []
            ignored_rows = []
            for item in v.get("items", []):
                stats["items"] += 1
                if is_non_song(item.get("raw_title", ""), item.get("raw_artist", "")):
                    stats["ignored"] += 1
                    statuses["ignored"] += 1
                    row = {
                        "source": item["source"],
                        "source_url": item["source_url"],
                        "position": item.get("position"),
                        "raw_title": item.get("raw_title"),
                        "raw_artist": item.get("raw_artist"),
                        "timestamp_sec": item.get("timestamp_sec"),
                        "matched_song_id": None,
                        "match_method": "non-song",
                        "import_status": "ignored",
                        "detail": "non-song",
                    }
                    ignored_rows.append(row)
                    item_rows.append(row)
                    rep["items"].append({**item, "status": "ignored"})
                else:
                    song_items.append(item)

            # ソース横断クラスタリング
            clusters = pair_cluster_items(song_items) if song_items else []

            # 各項目を解決し、クラスタの曲IDを決める
            ex_mentions = existing.get(vid, [])
            for cl in clusters:
                resolved = []
                for it in cl["items"]:
                    r = resolve_item(it, index, conn, ex_mentions, new_song_sids)
                    resolved.append(r)
                cl["resolved"] = resolved
                cl["ts"] = cluster_timestamp(cl)
                # ポータル優先で曲IDを採用
                ordered = sorted(
                    range(len(cl["items"])),
                    key=lambda i: (
                        0 if cl["items"][i]["source"] == "portal" else 1,
                        cl["items"][i].get("position") or 0,
                    ),
                )
                final_idx = None
                for i in ordered:
                    if resolved[i]["sid"] is not None:
                        final_idx = i
                        break
                cl["final_idx"] = final_idx
                cl["song_id"] = resolved[final_idx]["sid"] if final_idx is not None else None

            # 生ペアリングで漏れた同一曲・近時刻の異ソース・クラスタを統合
            if len(clusters) > 1:
                merged_any = True
                while merged_any:
                    merged_any = False
                    for i in range(len(clusters)):
                        if clusters[i] is None:
                            continue
                        for j in range(i + 1, len(clusters)):
                            if clusters[j] is None:
                                continue
                            ci, cj = clusters[i], clusters[j]
                            if ci["song_id"] is None or cj["song_id"] is None:
                                continue
                            if ci["song_id"] != cj["song_id"]:
                                continue
                            if not cluster_sources(ci).isdisjoint(cluster_sources(cj)):
                                continue
                            ti, tj = ci["ts"], cj["ts"]
                            if (
                                ti is not None
                                and tj is not None
                                and abs(ti - tj) > 10
                            ):
                                continue
                            ci["items"].extend(cj["items"])
                            ci["resolved"].extend(cj["resolved"])
                            ci["ts"] = cluster_timestamp(ci)
                            ordered = sorted(
                                range(len(ci["items"])),
                                key=lambda k: (
                                    0 if ci["items"][k]["source"] == "portal" else 1,
                                    ci["items"][k].get("position") or 0,
                                ),
                            )
                            final_idx = next(
                                (
                                    ordered[k]
                                    for k in range(len(ordered))
                                    if ci["resolved"][ordered[k]]["sid"] is not None
                                ),
                                None,
                            )
                            ci["final_idx"] = final_idx
                            ci["song_id"] = (
                                ci["resolved"][final_idx]["sid"]
                                if final_idx is not None
                                else None
                            )
                            clusters[j] = None
                            merged_any = True
                            break
                        if merged_any:
                            break
                clusters = [c for c in clusters if c is not None]

            used_ex = set()
            assignment = assign_existing_mentions(
                clusters, existing.get(vid, [])
            )

            def update_existing_mention(m, qual_sid, ts):
                changes = []
                new_conf = m["confidence"]
                if (m["confidence"] or 0) < 0.7:
                    new_conf = 0.95
                    changes.append("confidence")
                new_ts = m["timestamp_sec"]
                if ts is not None and (new_ts is None or (m["confidence"] or 0) < 0.7):
                    if new_ts != ts:
                        new_ts = ts
                        changes.append("timestamp")
                if changes:
                    conn.execute(
                        "UPDATE song_mentions SET confidence = ?, timestamp_sec = ? WHERE id = ?",
                        (new_conf, new_ts, m["id"]),
                    )
                    m["confidence"] = new_conf
                    m["timestamp_sec"] = new_ts
                    if "confidence" in changes:
                        stats["confidence_upgraded"] += 1
                    if "timestamp" in changes:
                        stats["timestamp_updated"] += 1
                return changes

            for ci_idx, cl in enumerate(clusters):
                final_sid = cl["song_id"]
                ts = cl["ts"]
                status = None
                matched_mention = None
                detail_common = ""
                if final_sid is None:
                    status = "unresolved"
                    unit_unresolved += len(cl["items"])
                    stats["unresolved"] += len(cl["items"])
                    for it, r in zip(cl["items"], cl["resolved"]):
                        unresolved[(it["raw_title"], it.get("raw_artist", ""))].append(
                            (vid, it.get("timestamp_sec"), it["source"])
                        )
                else:
                    unit_song_items += 1
                    matched_mention = assignment.get(ci_idx)
                    if matched_mention is not None:
                        outcome = "matched"
                    else:
                        candidates = [
                            m for m in existing.get(vid, []) if m["id"] not in used_ex
                        ]
                        matched_mention, outcome = choose_existing_mention(
                            candidates, final_sid, ts
                        )
                    if outcome == "conflict" and is_song_variant(
                        index, matched_mention, cl
                    ):
                        # 同一演奏の曲名表記違い: 外部の解決結果へmentionを付け替える
                        conn.execute(
                            "UPDATE song_mentions SET song_id = ? WHERE id = ?",
                            (final_sid, matched_mention["id"]),
                        )
                        matched_mention["song_id"] = final_sid
                        stats["mentions_reassigned"] += 1
                        stats["variant_matched"] += 1
                        outcome = "variant"
                    if outcome == "conflict":
                        status = "conflict"
                        unit_conflicts += 1
                        stats["conflict"] += len(cl["items"])
                        conflicts.append(
                            {
                                "video_id": vid,
                                "title": info["title"],
                                "channel": info["channel"],
                                "ts": ts,
                                "ext_title": cl["items"][0].get("raw_title"),
                                "ext_artist": cl["items"][0].get("raw_artist"),
                                "ext_sid": final_sid,
                                "ext_song": index.songs.get(final_sid, {}).get("title"),
                                "existing_id": matched_mention["id"],
                                "existing_sid": matched_mention["song_id"],
                                "existing_title": matched_mention["title"],
                                "existing_artist": matched_mention["artist"],
                                "existing_song": index.songs.get(
                                    matched_mention["song_id"], {}
                                ).get("title"),
                                "existing_conf": matched_mention["confidence"],
                                "method": cl["resolved"][cl["final_idx"]]["method"],
                                "source": cl["items"][cl["final_idx"]]["source"],
                            }
                        )
                    elif outcome in ("matched", "variant"):
                        status = "matched"
                        used_ex.add(matched_mention["id"])
                        stats["matched"] += len(cl["items"])
                        old_conf = matched_mention["confidence"]
                        changed = update_existing_mention(
                            matched_mention, final_sid, ts
                        )
                        detail_common = (
                            f"existing_id={matched_mention['id']} "
                            f"old_conf={old_conf} changes={','.join(changed) or '-'}"
                        )
                    else:
                        status = "missing_added"
                        # 新しいmentionを1クラスタ1件だけ追加
                        primary = cl["items"][cl["final_idx"]]
                        song = index.songs[final_sid]
                        cur = conn.execute(
                            """INSERT INTO song_mentions
                               (video_id, title, artist, timestamp_sec, source, evidence,
                                confidence, model, extracted_at, song_id)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (
                                vid,
                                song["title"],
                                song["artist"],
                                ts,
                                primary["source"],
                                cluster_evidence(cl),
                                0.95,
                                "external-setlist",
                                now,
                                final_sid,
                            ),
                        )
                        new_id = cur.lastrowid
                        matched_mention = {
                            "id": new_id,
                            "song_id": final_sid,
                            "timestamp_sec": ts,
                        }
                        used_ex.add(new_id)
                        stats["new_mentions"] += 1
                        stats["missing_added"] += len(cl["items"])
                        detail_common = f"added_mention_id={new_id}"
                        # 新規mentionを後続クラスタが誤って再利用しないよう既存一覧にも追加
                        ex_mentions.append(matched_mention)

                # クラスタ内の各項目を external_songs 行として記録
                for it, r in zip(cl["items"], cl["resolved"]):
                    match_method = r["method"] or "cluster"
                    detail = r["detail"] or ""
                    if r["sid"] != final_sid:
                        match_method = "cluster"
                        detail = (
                            f"own_sid={r['sid']} own_method={r['method']}; " + detail
                        ).strip()
                    if status == "matched" and detail:
                        detail = (detail_common + "; " + detail).strip()
                    elif status == "missing_added" and detail:
                        detail = (detail_common + "; " + detail).strip()
                    else:
                        detail = detail or detail_common
                    if status == "conflict" and matched_mention is not None:
                        detail = (
                            f"existing_id={matched_mention.get('id')} "
                            f"existing_sid={matched_mention.get('song_id')} "
                            f"existing_title={matched_mention.get('title')}"
                        )
                    row = {
                        "source": it["source"],
                        "source_url": it["source_url"],
                        "position": it.get("position"),
                        "raw_title": it.get("raw_title"),
                        "raw_artist": it.get("raw_artist"),
                        "timestamp_sec": it.get("timestamp_sec"),
                        "matched_song_id": final_sid if status in ("matched", "missing_added", "conflict") else None,
                        "match_method": match_method,
                        "import_status": status,
                        "detail": detail,
                    }
                    item_rows.append(row)
                    rep["items"].append(
                        {
                            **it,
                            "status": status,
                            "song_id": final_sid,
                            "method": match_method,
                            "detail": detail,
                        }
                    )
                    statuses[status] += 1
                    # 新曲は外部raw表記をエイリアスとして登録
                    if r.get("new_song_entry") is not None and status in (
                        "matched",
                        "missing_added",
                    ):
                        ensure_alias_for_new_song(
                            conn,
                            index,
                            it.get("raw_title", ""),
                            it.get("raw_artist", ""),
                            final_sid,
                        )

            # レポート・外部テーブル書き込み
            reports.append(rep)
            source_meta = v.get("source_meta", {})
            verified = (
                1
                if (unit_song_items > 0 and unit_unresolved == 0 and unit_conflicts == 0)
                else 0
            )
            if verified:
                stats["verified_videos"] += 1
                stats["verified_units"] += 1
                if not info["is_singing"]:
                    # メタデータだけでは歌唱判定を誤る配信でも、外部セトリが
                    # 揃っている場合は歌唱動画として扱う（予約投稿・縦型配信など）。
                    content_type = "karaoke_stream" if "歌枠" in info["title"] else "other_singing"
                    conn.execute(
                        """UPDATE video_classifications
                           SET is_singing = 1, content_type = ?, confidence = 0.95,
                               reason = ?, model = 'external-setlist', classified_at = ?
                           WHERE video_id = ?""",
                        (
                            content_type,
                            "note/portalの外部セトリに歌唱曲の記載があるため。",
                            now,
                            vid,
                        ),
                    )
                    db_videos[vid]["is_singing"] = 1
                    stats["classification_updated"] += 1
            # 既存の外部テーブル行をこの動画分だけ置換
            conn.execute("DELETE FROM external_songs WHERE video_id = ?", (vid,))
            conn.execute("DELETE FROM external_setlists WHERE video_id = ?", (vid,))
            # ソース順を安定化（note, portal）
            for src in sorted(v["sources"]):
                meta = source_meta.get(src, {})
                src_items = [
                    r for r in item_rows if r["source"] == src
                ]
                src_song_count = sum(
                    1 for r in src_items if r["import_status"] != "ignored"
                )
                conn.execute(
                    """INSERT INTO external_setlists
                       (video_id, source, source_url, external_title, external_date, member,
                        external_song_count, matched_count, missing_added, conflict_count,
                        verified, verified_at, note)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        vid,
                        src,
                        meta.get("url"),
                        meta.get("title"),
                        meta.get("date"),
                        meta.get("member"),
                        src_song_count,
                        sum(1 for r in src_items if r["import_status"] == "matched"),
                        sum(1 for r in src_items if r["import_status"] == "missing_added"),
                        sum(1 for r in src_items if r["import_status"] == "conflict"),
                        verified,
                        now if verified else None,
                        None,
                    ),
                )
            for r in sorted(
                item_rows,
                key=lambda x: (
                    0 if x["source"] == "portal" else 1,
                    x.get("position") or 0,
                ),
            ):
                conn.execute(
                    """INSERT INTO external_songs
                       (video_id, source, source_url, position, raw_title, raw_artist,
                        timestamp_sec, matched_song_id, match_method, import_status, detail, fetched_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        vid,
                        r["source"],
                        r["source_url"],
                        r["position"],
                        r["raw_title"],
                        r["raw_artist"],
                        r["timestamp_sec"],
                        r["matched_song_id"],
                        r["match_method"],
                        r["import_status"],
                        r["detail"],
                        now,
                    ),
                )

        # song_extractions.song_count を実際のmention数へ同期し、mentionがあるのに
        # 抽出行がない動画には行を挿入する
        sync_rows = conn.execute(
            """SELECT e.video_id, COUNT(m.id)
               FROM song_extractions e
               LEFT JOIN song_mentions m ON m.video_id = e.video_id
               GROUP BY e.video_id"""
        ).fetchall()
        for video_id, cnt in sync_rows:
            conn.execute(
                "UPDATE song_extractions SET song_count = ? WHERE video_id = ?",
                (cnt, video_id),
            )
        missing_extractions = conn.execute(
            """SELECT m.video_id, COUNT(*)
               FROM song_mentions m
               LEFT JOIN song_extractions e ON e.video_id = m.video_id
               WHERE e.video_id IS NULL
               GROUP BY m.video_id"""
        ).fetchall()
        for video_id, cnt in missing_extractions:
            conn.execute(
                """INSERT INTO song_extractions (video_id, status, song_count, error, raw_json, extracted_at)
                   VALUES (?, 'ok', ?, NULL, NULL, ?)""",
                (video_id, cnt, now),
            )
            stats["extractions_inserted"] += 1
        stats["extractions_synced"] = len(sync_rows)

        # サマリー表示
        print("=== SUMMARY ===")
        for k in sorted(stats):
            print(f"{k}: {stats[k]}")

        if args.verbose:
            for rep in reports:
                non_matched = [
                    it
                    for it in rep["items"]
                    if it["status"] in ("missing_added", "unresolved", "conflict")
                ]
                if not non_matched:
                    continue
                print(
                    f"\n[{rep['channel']}] {rep['video_id']} {rep['sources']} {rep['title'][:65]}"
                )
                for it in non_matched:
                    print(
                        f"  {it['status']:13} {it.get('timestamp_sec')!s:>6} "
                        f"{it['raw_title'][:55]!r} / {str(it.get('raw_artist'))[:30]!r} "
                        f"-> sid={it.get('song_id')} {it.get('method')} "
                        f"{it.get('detail','')[:90]}"
                    )

        if unresolved:
            print(
                f"\n=== UNRESOLVED ({sum(len(x) for x in unresolved.values())} items / {len(unresolved)} unique) ==="
            )
            for (rt, ra), occ in sorted(
                unresolved.items(), key=lambda kv: (-len(kv[1]), kv[0])
            ):
                vid, ts, src = occ[0]
                ch = db_videos.get(vid, {}).get("channel", "?")
                print(f"  [{len(occ)}x] {rt} / {ra}  (first: {ch} {vid} {ts} {src})")

        if conflicts:
            print(f"\n=== CONFLICTS ({len(conflicts)}) ===")
            for c in conflicts[:200]:
                print(
                    f"  {c['video_id']} {c['channel']} ts={c['ts']} "
                    f"ext={c['ext_title']!r}/{c['ext_artist']!r} -> sid{c['ext_sid']} {c['ext_song']!r}"
                    f" | db raw={c['existing_title']!r}/{c['existing_artist']!r} "
                    f"sid{c['existing_sid']} {c['existing_song']!r} conf={c['existing_conf']}"
                )

        if missing_videos:
            print(f"\n=== VIDEO NOT IN DB ({len(missing_videos)}) ===")
            for vid, meta, n in missing_videos[:50]:
                print(f"  {vid} {meta} items={n}")

        low_conf = conn.execute(
            "SELECT COUNT(*) FROM song_mentions WHERE confidence < 0.7"
        ).fetchone()[0]
        print(f"\nremaining low-confidence mentions (<0.7): {low_conf}")
        new_songs = conn.execute(
            """SELECT COUNT(*) FROM songs
               WHERE canonical_title IN (%s)"""
            % ",".join("?" * len(NEW_SONGS)),
            [e["title"] for e in NEW_SONGS],
        ).fetchone()[0]
        print(f"new song rows present: {new_songs}")
    except Exception:
        conn.execute("ROLLBACK")
        conn.close()
        raise

    if args.apply:
        conn.execute("COMMIT")
        print("COMMITTED (--apply)")
    else:
        conn.execute("ROLLBACK")
        print("ROLLED BACK (dry-run)")
    conn.close()


if __name__ == "__main__":
    main()
