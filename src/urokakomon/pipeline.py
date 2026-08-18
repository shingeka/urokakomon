"""日次オペレーション — 仕入れから販促までを 1 コマンドで回す."""
from __future__ import annotations

from typing import Any

from .analytics.dashboard import build_dashboard
from .build.cover import build_cover
from .build.epub import build_epub
from .build.kdp import build_kdp_package
from .ingest.blog import ingest_all
from .llm import LLM, LLMError
from .market.copy import generate_shorts, generate_x_campaign
from .market.publish import post_due
from .plan.planner import plan_books
from .store import Store
from .util import get_logger
from .write.writer import write_book

log = get_logger(__name__)


def make_llm(cfg, store: Store) -> LLM:
    return LLM(model=cfg.model, effort=cfg.effort, max_tokens=cfg.max_tokens, store=store,
               daily_budget_usd=float(cfg.get("automation.max_api_cost_usd_per_day", 0) or 0))


def run_daily(cfg, store: Store, approved: bool = False) -> dict[str, Any]:
    """毎日 1 回まわす想定の全自動運転.

    1. ブログの新着を仕入れる
    2. 素材が溜まっていれば新しい本を企画する
    3. 企画済みの本を執筆 → EPUB / 表紙 / KDP 登録シートまで作る
    4. 出版済みの本の販促を補充する
    5. 予約時刻を過ぎた投稿を送る
    6. ダッシュボードを更新する
    """
    llm = make_llm(cfg, store)
    report: dict[str, Any] = {}
    run_id = store.start_run("daily")
    try:
        report["ingest"] = ingest_all(cfg, store)

        min_chars = int(cfg.get("ingest.min_chars", 800))
        unused = [a for a in store.articles(min_chars=min_chars) if not a["used_in"]]
        per_book = int(cfg.get("book.chapters_min", 5)) * int(cfg.get("book.articles_per_chapter", 3))
        if len(unused) >= per_book:
            report["planned"] = plan_books(cfg, store, llm, want=1)
        else:
            log.info("未使用記事 %d 本（1冊分は %d 本）。企画は見送ります", len(unused), per_book)
            report["planned"] = []

        produced: list[str] = []
        for book in store.books():
            if book["status"] in ("planned", "drafted"):
                write_book(cfg, store, llm, book["id"])
                build_cover(cfg, store, book["id"])
                build_epub(cfg, store, book["id"])
                build_kdp_package(cfg, store, llm, book["id"])
                produced.append(book["id"])
        report["produced"] = produced
        if produced:
            log.info("出版準備が整いました: %s → out/<書籍ID>/KDP登録シート.md を確認して KDP に登録してください",
                     ", ".join(produced))

        # 販促の補充（在庫が少ない本から）
        replenished: list[str] = []
        for book in store.books():
            if book["status"] != "published":
                # ASIN が無い＝販売リンクが作れない。出版後に `uroka published` を実行すると
                # ここから販促が自動で回り始める
                continue
            queued = [p for p in store.queued_posts("x") if p["book_id"] == book["id"]]
            if len(queued) < int(cfg.get("marketing.x.posts_per_day", 3)) * 2:
                if cfg.get("marketing.x.enabled", True):
                    generate_x_campaign(cfg, store, llm, book["id"], singles=10)
                    replenished.append(book["id"])
            yt_queued = [p for p in store.queued_posts("youtube") if p["book_id"] == book["id"]]
            if cfg.get("marketing.youtube.enabled", True) and len(yt_queued) < 2:
                generate_shorts(cfg, store, llm, book["id"], count=2)
        report["marketing"] = replenished

        report["posted"] = post_due(cfg, store, approved=approved)
        report["dashboard"] = str(build_dashboard(cfg, store))
        store.finish_run(run_id, "ok", str(report))
    except LLMError as e:
        log.error("LLM の制約により中断しました: %s", e)
        store.finish_run(run_id, "stopped", str(e))
        report["error"] = str(e)
    except Exception as e:  # noqa: BLE001 — 日次実行は落とさず記録して次回に回す
        log.exception("日次実行でエラー")
        store.finish_run(run_id, "error", str(e))
        report["error"] = str(e)
    return report
