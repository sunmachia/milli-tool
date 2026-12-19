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
python collector.py   # channels.json の全チャンネルから2026年動画を取得
python comments.py    # コメントとタイムスタンプを取得（並列）
python classify.py    # 歌唱コンテンツの有無をGeminiで判定
python extract.py     # 歌唱動画から曲名・アーティストを抽出
python normalize.py   # 曲名の表記揺れを名寄せして楽曲マスタへ
python import_external.py          # 外部セトリ（note・ポータル）を照合（dry-run）
python import_external.py --apply  # 外部セトリをDBへ反映（1トランザクション）
python normalize.py                # 外部取り込み後の孤立曲整理・最終整合
python import_review.py data/manual_review/第一回.xlsx          # 手動確認シートを取り込み（dry-run）
python import_review.py data/manual_review/第一回.xlsx --apply  # 手動確認の判定をDBへ反映
python report.py      # output/ranking.md とCSVを出力
python review.py      # 手動確認リストとチェックシートを出力
```

## 手動確認チェックシートの取り込み

- `import_review.py` は xlsx / csv のチェックシートを読み、判定欄（`n` / `歌唱なし` 等）とメモ欄を `manual_review_decisions` テーブルへ保存する（既定はdry-run、`--apply`で反映）。
- `not_singing`（`n` / `no` / `歌唱なし` 等）の動画は `video_classifications` を歌唱なし（`is_singing=0`, `content_type='none'`, `confidence=1.0`）へ更新し、その動画の `song_mentions` を削除する。`review.py` の再出力と `report.py` の集計からも除外する。
- `singing`（`y` / `歌唱あり` 等）は判定のみ保存する。曲名・時刻のメモをmentionへ追加する処理は別途対応。
- `保留` は判定を保存するが、チェックシートには残す。
- 元ファイルは `data/manual_review/` に保管する（`data/` はGit管理外）。xlsxを読むため `openpyxl` を使用する（`requirements.txt` に追加済み）。

## 外部セトリ（note・うたわくポータル）の取り込み

- `import_external.py` は `data/external/notes/external_setlists.json` と `data/external/portal/{index.json,details/*.json}` を読み、2026年のDB動画と動画ID・タイムスタンプで照合する（既定はdry-run、`--apply`で反映、`--verbose`で詳細表示）。
- 動画×情報源の検証状況を `external_setlists`、曲ごとの照合結果を `external_songs` に保存する。同じ入力に対する再実行は冪等。
- 外部表記の誤りはDBへ持ち込まず、正規タイトルはDB側を優先する。新曲・表記揺れは `import_external.py` の `NEW_SONGS`・`MANUAL_TITLE_TITLES` / `RAW_TITLE_MAP` と `song_aliases` で補正する。
- `verified=1` の動画は `review.py` の手動確認項目から除外する。空のポータル詳細ページなど検証できない動画は `verified=0` とする。
- 情報源の期間カバレッジは異なる。ポータル一覧は 2025/11/14〜2026/12/16（2026年269件、うち詳細空5件）。noteは6チャンネル分（全422動画/6,604曲、2024年以降の記事を含む）で、2026年に該当するDB動画は161本。
- 2026年ポータルに存在するがYouTube側で非公開/削除済み（oEmbedでNot Found）の小廻こま3動画（`IZQFk5a61kA` 2026/01/16・9曲、`tF-l2uMGuhs` 2026/03/04・15曲、`m_ciByRfBWg` 2026/10/29・10曲、計34曲）はDB未収録でランキングに含まれない。

### 2026-12-19 時点の結果

- DB: 動画2,976本 / 歌唱判定841本 / コメント由来を含む歌唱記録5,901件 / 楽曲1,376曲 / エイリアス2,327件
- 外部照合: 289動画（検証済み284 / 空ポータル5）、外部項目6,968件（既存一致6,602 / 不足追加356 / 非楽曲として除外10 / 未解決0・競合0）
- ランキング: タレント集計1,365曲・5,800イベント（公式・切り抜きは参考枠）
- 手動確認: 第一回の判定で `not_singing` 51動画（チェックシート58行・mention 5件）を除外。残り114件（P1 31 / P2 24 / P3 59、うち空ポータル4本）

## 主な出力（`output/`）

- `ranking.md`：総合・ボカロ・ショート/メドレー部門・公式チャンネル参考・メンバー別ランキング
- `ranking_overall.csv` / `ranking_vocaloid.csv` / `ranking_short_vocaloid.csv` / `ranking_official.csv` / `ranking_by_member.csv`
- `manual_review.md` / `manual_review.csv`：手動確認リスト（優先度・カテゴリ別）
- `manual_review_checklist.md` / `manual_review_checklist.csv`：チェック欄・判定・メモ欄つきチェックシート

## 補足

- 各スクリプトは取得・処理済みデータをスキップする増分実行。
- 対象チャンネルは `channels.json` に追記する。
- 保存先は `data/milli.db`（SQLite）。`data/` と `output/` は Git 管理外。
- Gemini無料枠はモデルごとに1日あたりのリクエスト上限があります（例：`gemini-3.1-flash-lite` は500/日）。上限到達時は `--model gemini-3.5-flash-lite` など別モデルに切り替えるか、日を改めて再実行してください。
- `classify.py` / `extract.py` は `--workers`・`--rpm` で並列数とリクエスト間隔を調整できます（既定は10 RPM）。

## 注意

- `.env` は `.gitignore` で除外されています。**APIキーをソースコードに書かない・コミットしない**こと。
- キーが漏れた場合は、コンソールで無効化して再発行する。
