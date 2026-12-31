# milli-tool（MilliPro 集計パイプライン）

> このディレクトリは MilliPro 集計用の内部ツールです。Cloudflare Pages の公開対象はリポジトリ直下の `public/` のみで、このディレクトリはデプロイされません。
> スクリプトは `millipro/` に `cd` してから実行してください。

ミリプロ 2026年「最も歌われた曲」集計・分析プロジェクトの作業リポジトリ。

## セットアップ

1. 依存パッケージをインストール

   ```bash
   pip install -r requirements.txt
   ```

2. `.env.example` を `.env` にコピーし、APIキーを設定

   ```bash
   cp .env.example .env
   ```

   - `YOUTUBE_API_KEY`：Google Cloud Console で発行（YouTube Data API v3 を有効化）
   - `GEMINI_API_KEY`：Google AI Studio で発行

## パイプライン

```bash
python collector.py   # channels.json の全チャンネルから2026年動画を取得（既存動画のタイトル・概要欄等も更新）
python comments.py    # コメントとタイムスタンプを取得（並列。--refresh / --video ID で再取得可能）
python classify.py    # 歌唱コンテンツの有無をGeminiで判定
python extract.py     # 歌唱動画から曲名・アーティストを抽出
python normalize.py   # 曲名の表記揺れを名寄せして楽曲マスタへ
python import_external.py          # 外部セトリ（note・ポータル）を照合（dry-run）
python import_external.py --apply  # 外部セトリをDBへ反映（1トランザクション）
python normalize.py                # 外部取り込み後の孤立曲整理・最終整合
python extract_title_songs.py          # 0曲の歌唱動画のタイトルから既存曲を抽出（dry-run）
python extract_title_songs.py --apply  # タイトル抽出結果をmentionへ反映
python import_review.py data/manual_review/第一回.xlsx          # 手動確認シートを取り込み（dry-run）
python import_review.py data/manual_review/第一回.xlsx --apply  # 手動確認の判定をDBへ反映
python report.py      # output/ranking.md とCSVを出力
python review.py      # 手動確認リストとチェックシートを出力
python make_ranking_image.py  # 発表用 TOP 10 画像（総合・ボカロ）を output/ に出力
```

## 手動確認チェックシートの取り込み

- `import_review.py` は xlsx / csv のチェックシートを読み、判定欄（`n` / `歌唱なし` 等）とメモ欄を `manual_review_decisions` テーブルへ保存する（既定はdry-run、`--apply`で反映）。
- `not_singing`（`n` / `no` / `歌唱なし` 等）の動画は `video_classifications` を歌唱なし（`is_singing=0`, `content_type='none'`, `confidence=1.0`）へ更新し、その動画の `song_mentions` を削除する。`review.py` の再出力と `report.py` の集計からも除外する。
- `singing`（`y` / `歌唱あり` 等）は判定を保存し、メモ欄の `曲名 / アーティスト / 任意のタイムスタンプ` を解析して `song_mentions` へ追加・更新する（`source='manual_review'`, `confidence=1.0`）。疑問符付きの肯定は `singing`、`?` 単独は保留として扱う。
- 手動確認済み（`singing` / `not_singing`）の動画は `review.py` の全カテゴリから除外する。
- `保留` は判定を保存するが、チェックシートには残す。
- 元ファイルは `data/manual_review/` に保管する（`data/` はGit管理外）。xlsxを読むため `openpyxl` を使用する（`requirements.txt` に追加済み）。

## タイトルからの曲名抽出

- `extract_title_songs.py` は歌唱あり・mention 0件・未手動確認の動画を対象に、動画タイトルと既存曲名・別名を単語境界付きで照合し、最長一致の曲を `source='title'`（`confidence=0.8`）で追加する（既定はdry-run、`--apply`で反映）。
- クイズ・当てろ・難読歌詞・テスト・歌詞系チャレンジ・ランキング等のタイトルは誤抽出防止のため対象外。

## 外部セトリ（note・うたわくポータル）の取り込み

- `import_external.py` は `data/external/notes/external_setlists.json` と `data/external/portal/{index.json,details/*.json}` を読み、2026年のDB動画と動画ID・タイムスタンプで照合する（既定はdry-run、`--apply`で反映、`--verbose`で詳細表示）。
- 動画×情報源の検証状況を `external_setlists`、曲ごとの照合結果を `external_songs` に保存する。同じ入力に対する再実行は冪等。
- 外部表記の誤りはDBへ持ち込まず、正規タイトルはDB側を優先する。新曲・表記揺れは `import_external.py` の `NEW_SONGS`・`MANUAL_TITLE_TITLES` / `RAW_TITLE_MAP` と `song_aliases` で補正する。
- `verified=1` の動画は `review.py` の手動確認項目から除外する。空のポータル詳細ページなど検証できない動画は `verified=0` とする。
- 外部セトリが揃っているのにDB側の歌唱判定が `is_singing=0` だった動画は、外部セトリを根拠に歌唱あり（`model='external-setlist'`）へ再分類する。
- 情報源の期間カバレッジは異なる（2026-12-30取得）。ポータル一覧は2026年281動画（2026/01/05〜2026/12/25、詳細281件・うち曲なし6件）。noteは6チャンネル分433動画・6,754曲（2024年以降の記事を含む）で、DB上の2026年一致分は172動画（2026-12-29配信分まで）。最新の配信は情報源によっては未反映。
- 2026年ポータルに存在するがYouTube側で非公開/削除済み（oEmbedでNot Found）の小廻こま3動画（`IZQFk5a61kA` 2026/01/16・9曲、`tF-l2uMGuhs` 2026/03/04・15曲、`m_ciByRfBWg` 2026/10/29・10曲、計34曲）はDB未収録でランキングに含まれない。

### 2026-12-30 時点の結果

- DB: 動画3,119本 / 歌唱判定887本 / 歌唱記録6,284件 / 楽曲1,393曲 / エイリアス2,394件
- 外部照合: 303動画（検証済み297 / 空ポータル6）、外部項目7,281件（既存一致7,210 / 不足追加59 / 非楽曲として除外12 / 未解決0・競合0）。再照合で不足追加0・新規mention0を確認
- 外部セトリで歌唱判定を更新: 2動画（`hIa1WSGTTHE` 音ノ瀬らこ、`oM59lDPtOc4` 海琳あおい）。予約投稿のタイトル変更も `collector.py` で反映
- ランキング: タレント集計1,384曲・6,181イベント（公式・切り抜きは参考枠、公式ランキング81曲）。メンバー別は12名
- 手動確認: 累計判定71動画（`not_singing` 52 / `singing` 19）を除外し、残り104件（P1 13 / P2 24 / P3 67）。内訳はカテゴリ1が32件・2が5件・4が14件・5が53件

## 主な出力（`output/`）

- `ranking.md`：総合・ボカロ・ショート/メドレー部門・公式チャンネル参考・メンバー別ランキング
- `ranking_overall.csv` / `ranking_vocaloid.csv` / `ranking_short_vocaloid.csv` / `ranking_official.csv` / `ranking_by_member.csv`
- `manual_review.md` / `manual_review.csv`：手動確認リスト（優先度・カテゴリ別）
- `manual_review_checklist.md` / `manual_review_checklist.csv`：チェック欄・判定・メモ欄つきチェックシート
- `ranking_top10.png` / `ranking_vocaloid_top10.png`：発表用 TOP 10 画像（1920×1080、`make_ranking_image.py --preset overall|vocaloid|all` で生成）。各ランキングのTOP10楽曲それぞれについて、紐づく歌唱動画のうち最多再生の横動画（Shortを除く）をサムネイル付きで掲載する（1位が最大、2位→4位と段階的に縮小、5位〜10位は同サイズ）。横動画のカバーがない曲は、その曲を歌っている横動画（歌枠・初配信・3Dお披露目配信など）から選定し、両ランキングの15曲すべてで別動画になるよう調整している
- `ranking_top10_links.md` / `ranking_vocaloid_top10_links.md`：画像と同時に出力するツリー投稿用の動画リンク一覧（該当曲の歌唱開始タイムスタンプ付き）
- 画像生成の初回実行時は、表示用フォント（M PLUS Rounded 1c）と YouTube サムネイルを取得して `output/.cache/` にキャッシュする（ネットワーク接続が必要）

## 補足

- 各スクリプトは取得・処理済みデータをスキップする増分実行。コメント非公開だった動画を再取得する場合は `python comments.py --refresh --video VIDEO_ID`、YouTube側で後から変更されたタイトル・概要欄を反映する場合は `collector.py` を再実行する。
- 対象チャンネルは `channels.json` に追記する。
- 保存先は `data/milli.db`（SQLite）。`data/` と `output/` は Git 管理外。
- Gemini無料枠はモデルごとに1日あたりのリクエスト上限があります（例：`gemini-3.1-flash-lite` は500/日）。上限到達時は `--model gemini-3.5-flash-lite` など別モデルに切り替えるか、日を改めて再実行してください。
- `classify.py` / `extract.py` は `--workers`・`--rpm` で並列数とリクエスト間隔を調整できます（既定は10 RPM）。

## 注意

- `.env` は `.gitignore` で除外されています。**APIキーをソースコードに書かない・コミットしない**こと。
- キーが漏れた場合は、コンソールで無効化して再発行する。
