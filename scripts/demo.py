#!/usr/bin/env python3
"""API キー無しで会社の一連の流れを動かすデモ.

ダミーのブログ記事を仕込み、企画 → 執筆 → EPUB → 表紙 → KDP 登録シート →
X ポスト → ショート台本 まで、スタブ生成器で一気通貫に作る。
（原稿の中身はダミー。パイプラインが壊れていないことの確認用）

    python3 scripts/demo.py [出力先ディレクトリ]
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ["UROKA_LLM_STUB"] = "1"

from urokakomon.build.cover import build_cover           # noqa: E402
from urokakomon.build.epub import build_epub             # noqa: E402
from urokakomon.build.kdp import build_kdp_package       # noqa: E402
from urokakomon.config import load_config                # noqa: E402
from urokakomon.llm import LLM                           # noqa: E402
from urokakomon.market.copy import generate_shorts, generate_x_campaign  # noqa: E402
from urokakomon.market.publish import post_due           # noqa: E402
from urokakomon.analytics.dashboard import build_dashboard  # noqa: E402
from urokakomon.store import Store                       # noqa: E402
from urokakomon.util import iso, now_jst, setup_logging, sha1  # noqa: E402
from urokakomon.write.writer import write_book           # noqa: E402

TOPICS = [
    ("毎日更新をやめたら読まれるようになった話", "更新頻度"),
    ("記事タイトルを30分考えるようになった理由", "タイトル"),
    ("アクセス解析を見るのを週1にした", "計測"),
    ("書けない日のための下書きストック術", "習慣"),
    ("読者からの1通のメールで方針が変わった", "読者"),
    ("収益が初めて1万円を超えた月にやっていたこと", "収益"),
    ("外注をやめて自分で書き直した3ヶ月", "運営"),
    ("検索順位より読了率を見るようにした", "計測"),
    ("ブログを本にまとめようと思った日", "出版"),
    ("下書き100本から選ぶ基準", "編集"),
    ("継続の敵は完璧主義だった", "習慣"),
    ("プロフィール文を書き直したら問い合わせが増えた", "導線"),
    ("SNSからの流入を捨てた月の数字", "集客"),
    ("同じテーマで10記事書くと見えるもの", "設計"),
    ("書くのが怖くなったときにやること", "メンタル"),
]


def main() -> int:
    setup_logging(False)
    out_root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("out/demo")
    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    cfg.raw.setdefault("paths", {})["out_dir"] = str(out_root)
    cfg.raw["paths"]["data_dir"] = str(out_root / "data")
    cfg.raw.setdefault("marketing", {}).setdefault("x", {})["handle"] = "@demo_handle"

    store = Store(cfg.db_path)

    # 1) ダミーのブログ在庫
    for i, (title, tag) in enumerate(TOPICS, start=1):
        url = f"https://example.com/entry/{i:03d}"
        body = (f"## {title}\n\n" + f"{title}について書きます。" * 20
                + "\n\n## 具体的にやったこと\n\n" + "実際の手順はこうでした。" * 20
                + "\n\n## まとめ\n\n" + "この経験から学んだことです。" * 15)
        store.upsert_article({
            "id": sha1(url), "source": "デモブログ", "url": url, "title": title,
            "published_at": f"2024-{(i % 12) + 1:02d}-01", "text": body, "chars": len(body),
            "tags": tag, "fetched_at": iso(now_jst()),
        })

    # 2) 企画（本来は LLM。デモでは決め打ち）
    book_id = "demo-blog-to-book"
    articles = store.articles(min_chars=100)
    plan = {
        "title": "ブログを本にする技術",
        "subtitle": "3年分の記事を1冊にまとめるまで",
        "concept": "ブログを続けてきた人が、その記事群を Kindle 本として世に出せるようになる",
        "reader": "記事は書けるが本にする方法が分からない個人ブロガー",
        "why_it_sells": "在庫（過去記事）を持つ人が多いのに、束ね方の本が少ない",
        "chapters": [],
    }
    chunks = [articles[i:i + 3] for i in range(0, len(articles), 3)][:5]
    for i, chunk in enumerate(chunks, start=1):
        ids = [a["id"] for a in chunk]
        ch_title = ["なぜ記事は本にならないのか", "1冊の約束を決める", "章立てに落とす",
                    "本の文体に書き直す", "出してから売る"][i - 1]
        plan["chapters"].append({"title": ch_title, "angle": f"{ch_title}を扱う章",
                                 "article_ids": ids})
        store.upsert_chapter(book_id, i, title=ch_title, summary=f"{ch_title}を扱う章",
                             source_ids=",".join(ids))
        store.mark_used(ids, book_id)
    store.upsert_book(book_id, title=plan["title"], subtitle=plan["subtitle"], status="planned",
                      plan_json=json.dumps(plan, ensure_ascii=False), price=500)

    llm = LLM(store=store)

    # 3) 執筆 → 表紙 → EPUB → KDP 登録シート
    write_book(cfg, store, llm, book_id)
    build_cover(cfg, store, book_id)
    epub = build_epub(cfg, store, book_id)
    sheet = build_kdp_package(cfg, store, llm, book_id)

    # 4) 販促
    generate_x_campaign(cfg, store, llm, book_id, singles=4)
    generate_shorts(cfg, store, llm, book_id, count=1)
    post_due(cfg, store)          # dry_run 前提

    # 5) ダッシュボード
    dash = build_dashboard(cfg, store)
    store.close()

    print("\n=== デモ完了 ===")
    print(f"EPUB          : {epub}")
    print(f"KDP登録シート : {sheet}")
    print(f"ダッシュボード: {dash}")
    print(f"販促素材      : {out_root / book_id / 'marketing'} / {out_root / book_id / 'shorts'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
