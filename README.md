# すんすんの作業場 — SunSunmachi Works

すんすん（[@SunSunmachi](https://x.com/SunSunmachi)）が、作ったツールやサイトを気ままに置いておく個人ポータルです。

## 構成

```
.
├── public/      # Cloudflare Pages で公開する静的サイト（デプロイ対象）
└── millipro/    # MilliPro 集計用の内部ツール（デプロイ対象外・非公開データを含む）
```

- **公開するのは `public/` だけ**です。
- `millipro/` には過去の集計スクリプト・SQLite DB・手動確認シート・APIキー（`.env`）などが入っています。Cloudflare のデプロイ対象に含めないでください。
- `millipro/data/`、`millipro/output/`、`.env` は Git 管理外です（`.gitignore` 済み）。

## Cloudflare Pages へのデプロイ

### Git 連携を使う場合

- Framework preset：`None`
- Build command：空欄（ビルド不要）
- Build output directory：`public`
- ルートディレクトリ：`/`（リポジトリ直下）

### 手元から直接アップロードする場合

```bash
npx wrangler pages deploy public --project-name=<Cloudflareのプロジェクト名>
```

> `.dev.vars` や Cloudflare の API トークンなどは絶対に `public/` に置かないでください。

## サイトの編集

- `public/index.html`：トップ（Works 一覧）
- `public/profile.html`：プロフィール
- `public/terms.html`：利用規約
- `public/privacy.html`：プライバシーポリシー
- `public/copyright.html`：権利表記
- `public/assets/css/style.css`：共通スタイル
- `public/assets/js/theme.js`：ツールページのライト/ダークテーマ切替
- `public/assets/img/`：アイコン・アバター画像
- `public/tools/mosaic/`：フォトモザイクツール（`main.js` / `mosaic.js` / `worker.js` / `style.css`）
- `public/tools/image-compress/`：画像圧縮・リサイズツール（`main.js` / `style.css`）

ローカルで確認する場合：

```bash
python3 -m http.server 8787 --directory public
```

## 権利・注意

- 当サイトは個人による非公式サイトです。ミリプロ公式および関係各社とは一切関係ありません。
- 権利表記・利用規約・プライバシーポリシーは初版のひな形です。公開するコンテンツが増えたら内容を見直してください。
- `millipro/` のデータや集計結果は外部に公開しない方針です。
