"""uroka — 自動出版社のコマンドライン."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from .analytics.dashboard import build_dashboard
from .analytics.kdp_report import import_kdp_csv
from .build.cover import build_cover
from .build.epub import build_epub
from .build.kdp import build_kdp_package
from .config import DEFAULT_CONFIG_PATH, load_config
from .ingest.blog import ingest_all
from .market.copy import generate_shorts, generate_x_campaign
from .market.publish import post_due
from .pipeline import make_llm, run_daily
from .plan.planner import plan_books
from .store import Store
from .util import get_logger, setup_logging

log = get_logger(__name__)


def _books(store: Store, args) -> list[str]:
    if getattr(args, "book", None):
        return [args.book]
    if getattr(args, "all", False):
        return [b["id"] for b in store.books()]
    latest = store.books()
    if not latest:
        log.error("書籍がありません。まず `uroka plan` を実行してください")
        return []
    return [latest[-1]["id"]]


def cmd_init(args) -> int:
    root = Path.cwd()
    if not (root / DEFAULT_CONFIG_PATH).exists():
        log.error("config/company.yml が見つかりません（リポジトリのルートで実行してください）")
        return 1
    if not (root / ".env").exists() and (root / ".env.example").exists():
        shutil.copy(root / ".env.example", root / ".env")
        log.info(".env を作成しました。API キーを入れてください")
    cfg = load_config(args.config)
    Store(cfg.db_path).close()
    log.info("初期化しました: %s / %s", cfg.db_path, cfg.out_dir)
    print("\n次にやること:")
    print("  1. config/company.yml の sources に自分のブログURLを入れる")
    print("  2. .env に ANTHROPIC_API_KEY を入れる")
    print("  3. uroka ingest → uroka plan → uroka write → uroka build")
    return 0


def cmd_ingest(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        stats = ingest_all(cfg, store)
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_plan(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        ids = plan_books(cfg, store, make_llm(cfg, store), want=args.want)
    for book_id in ids:
        print(book_id)
    return 0 if ids else 1


def cmd_write(args) -> int:
    from .write.writer import write_book

    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        for book_id in _books(store, args):
            write_book(cfg, store, make_llm(cfg, store), book_id, force=args.force)
    return 0


def cmd_build(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        llm = make_llm(cfg, store)
        for book_id in _books(store, args):
            build_cover(cfg, store, book_id)
            epub = build_epub(cfg, store, book_id)
            sheet = build_kdp_package(cfg, store, llm, book_id)
            print(f"{book_id}\n  EPUB: {epub}\n  登録シート: {sheet}")
    return 0


def cmd_cover(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        for book_id in _books(store, args):
            print(build_cover(cfg, store, book_id))
    return 0


def cmd_market(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        llm = make_llm(cfg, store)
        for book_id in _books(store, args):
            if args.channel in ("x", "all"):
                generate_x_campaign(cfg, store, llm, book_id, singles=args.singles)
            if args.channel in ("youtube", "all"):
                generate_shorts(cfg, store, llm, book_id, count=args.shorts)
    return 0


def cmd_post(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        stats = post_due(cfg, store, channel=args.channel, limit=args.limit, approved=args.yes)
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_daily(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        report = run_daily(cfg, store, approved=args.yes)
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 1 if report.get("error") else 0


def cmd_import_sales(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        stats = import_kdp_csv(store, args.path)
        build_dashboard(cfg, store)
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_dashboard(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        print(build_dashboard(cfg, store))
    return 0


def cmd_publish_done(args) -> int:
    """KDP で出版が完了したら ASIN を登録する（販促リンクがこれで有効になる）."""
    from .util import iso, now_jst

    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        if store.book(args.book) is None:
            log.error("書籍が見つかりません: %s", args.book)
            return 1
        store.upsert_book(args.book, asin=args.asin, status="published",
                          published_at=iso(now_jst()))
    log.info("出版済みとして記録しました: %s (ASIN=%s)", args.book, args.asin)
    return 0


def cmd_status(args) -> int:
    cfg = load_config(args.config)
    with Store(cfg.db_path) as store:
        arts = store.conn.execute(
            "SELECT COUNT(*) n, SUM(CASE WHEN used_in='' THEN 1 ELSE 0 END) unused FROM articles"
        ).fetchone()
        print(f"会社: {cfg.company_name}（{'DRY-RUN' if cfg.dry_run else '本番モード'}）")
        print(f"記事在庫: {arts['n']} 本（未使用 {arts['unused'] or 0}）")
        print(f"今月の企画: {store.books_this_month()} / {cfg.get('automation.max_books_per_month', 2)} 冊")
        print(f"本日の LLM 費用: ${store.cost_today():.2f} / "
              f"${float(cfg.get('automation.max_api_cost_usd_per_day', 0) or 0):.2f}")
        print("\n--- 書籍 ---")
        for b in store.books():
            chars = sum(len(c["text"] or "") for c in store.chapters(b["id"]))
            print(f"  [{b['status']:9}] {b['id']:24} {b['title']} ({chars:,}字)"
                  f"{' ASIN=' + b['asin'] if b['asin'] else ''}")
        print("\n--- 投稿キュー ---")
        for row in store.conn.execute(
                "SELECT channel, status, COUNT(*) n FROM posts GROUP BY channel, status"):
            print(f"  {row['channel']:8} {row['status']:8} {row['n']}")
        nxt = store.conn.execute(
            "SELECT scheduled_at, channel, substr(body,1,40) b FROM posts "
            "WHERE status='queued' ORDER BY scheduled_at LIMIT 5").fetchall()
        for row in nxt:
            print(f"  次: {row['scheduled_at']} [{row['channel']}] {row['b']}…")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="uroka", description="ブログ資産を Kindle 本に変えて売る自動出版社")
    p.add_argument("-c", "--config", default=str(DEFAULT_CONFIG_PATH), help="設定ファイル")
    p.add_argument("-v", "--verbose", action="store_true", help="詳細ログ")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, func, help_: str):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(func=func)
        return sp

    add("init", cmd_init, "初期化（.env と DB を用意）")
    add("ingest", cmd_ingest, "ブログ記事を仕入れる")

    sp = add("plan", cmd_plan, "在庫から書籍を企画する")
    sp.add_argument("--want", type=int, default=1, help="企画する冊数")

    for name, func, help_ in (("write", cmd_write, "原稿を執筆する"),
                              ("build", cmd_build, "EPUB・表紙・KDP登録シートを作る"),
                              ("cover", cmd_cover, "表紙だけ作り直す")):
        sp = add(name, func, help_)
        sp.add_argument("--book", help="書籍ID（省略時は最新の1冊）")
        sp.add_argument("--all", action="store_true", help="全書籍が対象")
        if name == "write":
            sp.add_argument("--force", action="store_true", help="執筆済みの章も書き直す")

    sp = add("market", cmd_market, "販促素材（Xポスト・ショート台本）を作る")
    sp.add_argument("--book")
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--channel", choices=["x", "youtube", "all"], default="all")
    sp.add_argument("--singles", type=int, default=10, help="X 単発ポストの本数")
    sp.add_argument("--shorts", type=int, default=2, help="ショート動画の本数")

    sp = add("post", cmd_post, "予約時刻を過ぎた投稿を送る")
    sp.add_argument("--channel", choices=["x", "youtube"], default=None)
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--yes", action="store_true", help="人間の承認済みとして実際に送信する")

    sp = add("daily", cmd_daily, "仕入れ〜販促までの日次全自動運転")
    sp.add_argument("--yes", action="store_true", help="投稿まで実行する")

    sp = add("import-sales", cmd_import_sales, "KDP の売上CSVを取り込む")
    sp.add_argument("path", help="KDP からダウンロードした CSV/TSV")

    add("dashboard", cmd_dashboard, "ダッシュボード HTML を生成")

    sp = add("published", cmd_publish_done, "KDP 出版完了を記録（ASIN 登録）")
    sp.add_argument("book", help="書籍ID")
    sp.add_argument("asin", help="Amazon の ASIN")

    add("status", cmd_status, "会社の現況を表示")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001
        log.error("%s", e)
        if args.verbose:
            raise
        return 1


if __name__ == "__main__":
    sys.exit(main())
