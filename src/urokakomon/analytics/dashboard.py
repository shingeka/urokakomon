"""経営ダッシュボード — 売上・在庫・投稿実績を 1 枚の HTML にまとめる."""
from __future__ import annotations

from collections import defaultdict
from html import escape
from pathlib import Path

from ..store import Store
from ..util import ensure_dir, get_logger, now_jst

log = get_logger(__name__)

KENP_YEN_PER_PAGE = 0.5   # KENP 単価の目安（実績が出たら実数に置き換える）


def _summary(store: Store) -> dict[str, object]:
    sales = store.sales()
    by_month: dict[str, dict[str, float]] = defaultdict(lambda: {"units": 0, "kenp": 0, "royalty": 0.0})
    by_title: dict[str, dict[str, float]] = defaultdict(lambda: {"units": 0, "kenp": 0, "royalty": 0.0})
    for s in sales:
        month = s["date"][:7]
        for bucket, key in ((by_month, month), (by_title, s["title"] or s["asin"] or "(不明)")):
            bucket[key]["units"] += s["units"]
            bucket[key]["kenp"] += s["kenp"]
            bucket[key]["royalty"] += s["royalty"]
    return {"by_month": dict(sorted(by_month.items())), "by_title": dict(by_title)}


def _table(headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    if not rows:
        body = f'<tr><td colspan="{len(headers)}" class="empty">データがありません</td></tr>'
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def build_dashboard(cfg, store: Store) -> Path:
    data = _summary(store)
    books = store.books()
    posts = store.conn.execute(
        "SELECT channel, status, COUNT(*) n FROM posts GROUP BY channel, status").fetchall()
    articles = store.conn.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(chars),0) c, "
        "SUM(CASE WHEN used_in='' THEN 1 ELSE 0 END) unused FROM articles").fetchone()
    cost = store.conn.execute(
        "SELECT COALESCE(SUM(usd),0) usd FROM costs").fetchone()["usd"]

    month_rows = [
        [m, f"{int(v['units']):,}", f"{int(v['kenp']):,}",
         f"¥{v['royalty']:,.0f}",
         f"¥{v['royalty'] + v['kenp'] * KENP_YEN_PER_PAGE:,.0f}"]
        for m, v in data["by_month"].items()
    ]
    title_rows = sorted(
        ([t, f"{int(v['units']):,}", f"{int(v['kenp']):,}", f"¥{v['royalty']:,.0f}"]
         for t, v in data["by_title"].items()),
        key=lambda r: float(r[3].replace("¥", "").replace(",", "")), reverse=True)
    book_rows = [[b["id"], b["title"], b["status"], b["asin"] or "-",
                  f"¥{b['price']:,}", (b["published_at"] or "-")[:10]] for b in books]
    post_rows = [[p["channel"], p["status"], str(p["n"])] for p in posts]

    total_royalty = sum(v["royalty"] for v in data["by_month"].values())
    total_kenp = sum(v["kenp"] for v in data["by_month"].values())
    est_total = total_royalty + total_kenp * KENP_YEN_PER_PAGE

    html = f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(cfg.company_name)} ダッシュボード</title>
<style>
  :root {{ color-scheme: light dark; --fg:#111; --bg:#fff; --muted:#666; --line:#ddd; --accent:#b45309; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --fg:#e5e7eb; --bg:#0f172a; --muted:#94a3b8; --line:#334155; --accent:#fbbf24; }} }}
  body {{ font-family: system-ui, -apple-system, "Hiragino Sans", "Noto Sans JP", sans-serif;
         margin: 0 auto; max-width: 960px; padding: 24px; color: var(--fg); background: var(--bg);
         line-height: 1.7; }}
  h1 {{ font-size: 1.5rem; margin-bottom: 0.2em; }}
  h2 {{ font-size: 1.1rem; margin-top: 2em; border-bottom: 2px solid var(--accent);
        display: inline-block; padding-bottom: 2px; }}
  .kpis {{ display: flex; flex-wrap: wrap; gap: 12px; margin: 20px 0; }}
  .kpi {{ flex: 1 1 160px; border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; }}
  .kpi .label {{ font-size: 0.8rem; color: var(--muted); }}
  .kpi .value {{ font-size: 1.5rem; font-weight: 700; }}
  table {{ border-collapse: collapse; width: 100%; margin-top: 10px; font-size: 0.92rem; }}
  th, td {{ border-bottom: 1px solid var(--line); padding: 7px 8px; text-align: left; }}
  th {{ color: var(--muted); font-weight: 600; }}
  td.empty {{ color: var(--muted); text-align: center; padding: 18px; }}
  .note {{ color: var(--muted); font-size: 0.85rem; margin-top: 8px; }}
</style></head><body>
<h1>{escape(cfg.company_name)}</h1>
<p class="note">生成日時: {now_jst().strftime('%Y-%m-%d %H:%M')} JST</p>

<div class="kpis">
  <div class="kpi"><div class="label">推定売上（累計）</div><div class="value">¥{est_total:,.0f}</div></div>
  <div class="kpi"><div class="label">販売部数</div>
    <div class="value">{int(sum(v['units'] for v in data['by_month'].values())):,}</div></div>
  <div class="kpi"><div class="label">KENP 既読ページ</div><div class="value">{int(total_kenp):,}</div></div>
  <div class="kpi"><div class="label">刊行点数</div><div class="value">{len(books)}</div></div>
  <div class="kpi"><div class="label">在庫記事（未使用）</div>
    <div class="value">{articles['unused'] or 0}/{articles['n']}</div></div>
  <div class="kpi"><div class="label">LLM 費用（累計）</div><div class="value">${cost:,.2f}</div></div>
</div>

<h2>月次</h2>
{_table(["月", "販売部数", "KENP", "ロイヤリティ", "KENP込み推定"], month_rows)}
<p class="note">KENP は 1 ページ {KENP_YEN_PER_PAGE} 円で概算。実績が出たら
analytics/dashboard.py の KENP_YEN_PER_PAGE を実数に更新してください。</p>

<h2>作品別</h2>
{_table(["書名", "販売部数", "KENP", "ロイヤリティ"], title_rows)}

<h2>ラインナップ</h2>
{_table(["ID", "書名", "状態", "ASIN", "価格", "出版日"], book_rows)}

<h2>販促の稼働状況</h2>
{_table(["チャネル", "状態", "件数"], post_rows)}
</body></html>
"""
    out = ensure_dir(Path(cfg.out_dir)) / "dashboard.html"
    out.write_text(html, encoding="utf-8")
    log.info("ダッシュボードを生成: %s", out)
    return out
