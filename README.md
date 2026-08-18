# うろかこもん出版 — ブログ資産を Kindle 本に変えて売る、一人出版社の自動化

過去に書いたブログ記事を**在庫**とみなし、Kindle 本に組み直して出版し、
X と YouTube ショートで集客し続ける仕組みです。収入源は Kindle の販売と KENP（Unlimited 既読ページ）。

```
ブログ ──▶ 記事DB ──▶ 書籍企画 ──▶ 原稿 ──▶ EPUB＋表紙＋KDP登録シート
                                                   │
                                          【人間】KDPに登録（15分）
                                                   │
                                                   ▼
                          X ポスト / YouTube ショート ──▶ 売上 ──▶ ダッシュボード
```

## クイックスタート

```bash
pip install -e ".[cover]"      # 依存（表紙のPNG化を含む）
uroka init                     # .env と台帳を作る

# config/company.yml を編集：ブログURL・ペンネーム・想定読者・Xアカウント
# .env に ANTHROPIC_API_KEY を入れる

uroka ingest                   # ブログを丸ごと仕入れる
uroka plan                     # 在庫から1冊分の企画を立てる
uroka write                    # 章ごとに本の文体へ書き直す
uroka build                    # EPUB・表紙・KDP登録シート を出力

# out/<書籍ID>/ を確認して KDP に登録（→ docs/03_KDP出版チェックリスト.md）
uroka published <書籍ID> <ASIN>
uroka market                   # X ポスト・ショート台本/動画 を作りキューへ
uroka post --yes               # 予約時刻を過ぎた投稿を送信
uroka daily --yes              # ここまでを毎日1コマンドで
```

API キー無しで動作を見たいとき：

```bash
python3 scripts/demo.py        # ダミー原稿で EPUB まで一式（out/demo/）
```

## できること / できないこと

| | |
|---|---|
| ✅ ブログの全記事取り込み（RSS/Atom/sitemap 自動探索・robots.txt 遵守） | |
| ✅ 記事群を「一冊の約束」を持つ書籍企画に束ねる | |
| ✅ 章ごとの書き直し（ブログ文体 → 書籍文体）・まえがき/あとがき | |
| ✅ EPUB3 生成（縦書き対応・目次・NCX 同梱）／表紙 SVG→JPEG ／ KDP 登録シート | |
| ✅ X の単発ポスト・スレッド生成と予約投稿（OAuth 1.0a 自前実装） | |
| ✅ YouTube ショートの台本・縦型動画生成とアップロード | |
| ✅ KDP 売上 CSV の取り込みとダッシュボード | |
| ❌ **KDP への自動出版** — 公開 API が存在しない。ブラウザ自動化は規約違反リスクのため採用しない | |
| ❌ 完全放置での運用 — 出版可否と品質確認は人間が行う設計（`human_review_required`） | |

## 安全装置

`config/company.yml` の `automation`：`dry_run`（投稿しない）、`human_review_required`（`--yes` 必須）、
`max_books_per_month`（粗製濫造の防止）、`max_api_cost_usd_per_day`（LLM 費用の上限）。
**初期値はすべて安全側**。慣れてから外してください。

## ドキュメント

| | |
|---|---|
| [00 はじめに](docs/00_はじめに.md) | 全体像と 30 分での立ち上げ |
| [01 事業計画](docs/01_事業計画.md) | 収益構造・原価・KPI・成長段階 |
| [02 運用マニュアル](docs/02_運用マニュアル.md) | 日次/週次/月次の作業とトラブル対応 |
| [03 KDP出版チェックリスト](docs/03_KDP出版チェックリスト.md) | 人間がやる唯一の作業 |
| [04 マーケティング戦略](docs/04_マーケティング戦略.md) | X とショート動画の実務 |
| [05 法務とリスク](docs/05_法務とリスク.md) | 著作権・KDP規約・景表法・税務 |

## 構成

```
config/company.yml         経営判断はすべてここ（本の設計・価格・投稿頻度・安全装置）
prompts/*.md               編集方針そのもの。プログラマでなくても直せる場所
src/urokakomon/
  ingest/                  ブログの仕入れ（フィード探索・本文抽出）
  plan/                    書籍企画
  write/                   執筆
  build/                   EPUB・表紙・KDP登録シート
  market/                  X / YouTube ショート・投稿スケジューラ
  analytics/               売上取り込み・ダッシュボード
  pipeline.py, cli.py      日次オペレーションとコマンド
data/company.sqlite3       会社の記憶（記事・書籍・投稿キュー・売上）。バックアップはこれだけでよい
```

## テスト

```bash
python -m unittest discover -s tests -v
```
