# milli-tool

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
python report.py      # output/ranking.md とCSVを出力
python review.py      # 手動確認リストとチェックシートを出力
```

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
