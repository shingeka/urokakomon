PY ?= python3

.PHONY: setup ingest plan write build market daily report test clean

setup:      ## 依存インストール（編集可能インストール）
	$(PY) -m pip install -e ".[dev]"

ingest:     ## ブログ記事を取り込む
	$(PY) -m urokakomon.cli ingest

plan:       ## 書籍企画を立てる
	$(PY) -m urokakomon.cli plan

write:      ## 原稿を執筆する
	$(PY) -m urokakomon.cli write --all

build:      ## EPUB・表紙・KDP登録シートを生成
	$(PY) -m urokakomon.cli build --all

market:     ## X / ショート動画の販促素材を生成し予約投稿キューへ
	$(PY) -m urokakomon.cli market --all

daily:      ## 日次の全自動運転
	$(PY) -m urokakomon.cli daily

report:     ## 売上ダッシュボードを生成
	$(PY) -m urokakomon.cli dashboard

test:
	$(PY) -m unittest discover -s tests -v

clean:
	rm -rf out build dist **/__pycache__
