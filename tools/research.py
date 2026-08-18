#!/usr/bin/env python3
"""研究ポートフォリオ台帳（research/portfolio.yml）を検証・集計し、docs/STATUS.md を生成する。

使い方:
    python3 tools/research.py check     # 台帳の書式チェック（CI 用、問題があれば exit 1）
    python3 tools/research.py status    # 端末に現況サマリを表示
    python3 tools/research.py render    # docs/STATUS.md を生成
    python3 tools/research.py status --json   # 機械可読な JSON を出力

オプション: --today YYYY-MM-DD で基準日を上書き（テスト用）
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "research" / "portfolio.yml"
STATUS_MD = ROOT / "docs" / "STATUS.md"

STATUS_LABELS = {
    "action_required": "要対応",
    "revision": "改訂中",
    "under_review": "査読中",
    "in_preparation": "準備中",
    "irb": "倫理申請中",
    "submitted_abstract": "演題提出済",
    "rejected": "不採択（次を検討）",
    "accepted": "採択",
    "published": "掲載済",
    "dormant": "休止中",
}
# 進行中とみなす状態（停滞チェックの対象）
ACTIVE = {
    "action_required",
    "revision",
    "under_review",
    "in_preparation",
    "irb",
    "submitted_abstract",
    "rejected",
}
KIND_LABELS = {
    "case_report": "症例報告",
    "original_article": "原著",
    "clinical_study": "臨床研究",
    "conference_abstract": "学会演題",
    "protocol_library": "実験手順書",
}
ROLE_LABELS = {
    "first_author": "筆頭",
    "co_author": "共著",
    "co_investigator": "分担研究者",
    "owner": "管理者",
}
REQUIRED_KEYS = ("id", "title", "kind", "status")


def parse_date(value):
    if value in (None, "", "null"):
        return None
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value))


def load(path: Path = LEDGER) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def validate(data: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict) or "projects" not in data:
        return ["portfolio.yml に projects がありません"]
    seen: set[str] = set()
    for i, p in enumerate(data.get("projects") or []):
        where = p.get("id") or f"projects[{i}]"
        for key in REQUIRED_KEYS:
            if not p.get(key):
                errors.append(f"{where}: 必須項目 '{key}' がありません")
        if p.get("id") in seen:
            errors.append(f"{where}: id が重複しています")
        seen.add(p.get("id"))
        if p.get("status") not in STATUS_LABELS:
            errors.append(f"{where}: 未知の status '{p.get('status')}'")
        for field, value in (("due", (p.get("next_action") or {}).get("due")),):
            try:
                parse_date(value)
            except ValueError:
                errors.append(f"{where}: {field} の日付形式が不正です（{value}）")
        for ev in p.get("timeline") or []:
            try:
                parse_date(ev.get("date"))
            except ValueError:
                errors.append(f"{where}: timeline の日付形式が不正です（{ev.get('date')}）")
    return errors


def enrich(data: dict, today: dt.date) -> list[dict]:
    stale_days = int((data.get("meta") or {}).get("stale_days", 21))
    rows = []
    for p in data.get("projects") or []:
        events = [e for e in (p.get("timeline") or []) if e.get("date")]
        dates = sorted(parse_date(e["date"]) for e in events)
        last = dates[-1] if dates else None
        na = p.get("next_action") or {}
        due = parse_date(na.get("due"))
        row = dict(p)
        row["last_event"] = last.isoformat() if last else None
        row["days_since"] = (today - last).days if last else None
        row["due"] = due.isoformat() if due else None
        row["days_to_due"] = (due - today).days if due else None
        row["is_active"] = p.get("status") in ACTIVE
        row["is_overdue"] = bool(due and due < today and row["is_active"])
        row["is_due_soon"] = bool(due and 0 <= (due - today).days <= 7 and row["is_active"])
        row["is_stale"] = bool(
            row["is_active"] and row["days_since"] is not None and row["days_since"] > stale_days
        )
        rows.append(row)
    return rows


def sort_key(row: dict):
    """期限が近い順。期限なしは最後に。"""
    return (row["days_to_due"] if row["days_to_due"] is not None else 10**6, row.get("id", ""))


def _next_action(row: dict) -> str:
    return ((row.get("next_action") or {}).get("what") or "—").replace("\n", " ")


def _venue(row: dict) -> str:
    v = row.get("venue") or {}
    name = v.get("journal") or v.get("meeting") or v.get("study_type") or v.get("location") or "—"
    ms = v.get("ms_id") or v.get("receipt_no")
    return f"{name}<br>`{ms}`" if ms else name


def render_markdown(data: dict, rows: list[dict], today: dt.date) -> str:
    meta = data.get("meta") or {}
    active = [r for r in rows if r["is_active"]]
    urgent = sorted([r for r in active if r["is_overdue"] or r["is_due_soon"]], key=sort_key)
    stale = sorted([r for r in active if r["is_stale"] and r not in urgent], key=sort_key)

    out: list[str] = []
    out.append("# 研究ステータス（自動生成）")
    out.append("")
    out.append(
        f"生成日: {today.isoformat()} ／ 台帳更新日: {meta.get('updated', '—')} ／ "
        f"進行中 {len(active)} 件・全 {len(rows)} 件"
    )
    out.append("")
    out.append("> このファイルは `python3 tools/research.py render` が生成します。手で編集せず、")
    out.append("> `research/portfolio.yml` を編集してください。")
    out.append("")

    out.append("## 1. いま動かすもの（期限切れ・7日以内）")
    out.append("")
    if urgent:
        out.append("| 期限 | 状況 | 案件 | 次のアクション |")
        out.append("| --- | --- | --- | --- |")
        for r in urgent:
            mark = "🔴 超過" if r["is_overdue"] else "🟠 直近"
            days = r["days_to_due"]
            when = f"{r['due']}（{'+' if days is not None and days >= 0 else ''}{days}日）"
            out.append(f"| {when} | {mark} | **{r.get('title_ja') or r['title']}** | {_next_action(r)} |")
    else:
        out.append("期限切れ・直近期限の案件はありません。")
    out.append("")

    out.append(f"## 2. 停滞（{meta.get('stale_days', 21)}日以上動きなし）")
    out.append("")
    if stale:
        out.append("| 最終更新 | 経過 | 案件 | 次のアクション |")
        out.append("| --- | --- | --- | --- |")
        for r in stale:
            out.append(
                f"| {r['last_event']} | {r['days_since']}日 | **{r.get('title_ja') or r['title']}** | {_next_action(r)} |"
            )
    else:
        out.append("停滞している案件はありません。")
    out.append("")

    out.append("## 3. 全案件")
    out.append("")
    out.append("| 案件 | 種別 / 立場 | 状態 | 投稿先・実施先 | 次のアクション | 期限 | 最終更新 |")
    out.append("| --- | --- | --- | --- | --- | --- | --- |")
    for r in sorted(rows, key=lambda x: (not x["is_active"], sort_key(x))):
        kind = KIND_LABELS.get(r.get("kind"), r.get("kind", "—"))
        role = ROLE_LABELS.get(r.get("role"), r.get("role", "—"))
        out.append(
            f"| **{r.get('title_ja') or r['title']}**<br>`{r['id']}` | {kind} / {role} | "
            f"{STATUS_LABELS.get(r['status'], r['status'])} | {_venue(r)} | {_next_action(r)} | "
            f"{r['due'] or '—'} | {r['last_event'] or '—'} |"
        )
    out.append("")

    out.append("## 4. 状態別の件数")
    out.append("")
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    out.append("| 状態 | 件数 |")
    out.append("| --- | --- |")
    for status, label in STATUS_LABELS.items():
        if status in counts:
            out.append(f"| {label} | {counts[status]} |")
    out.append("")
    return "\n".join(out) + "\n"


def render_console(data: dict, rows: list[dict], today: dt.date) -> str:
    active = [r for r in rows if r["is_active"]]
    lines = [f"■ 研究ステータス {today.isoformat()}（進行中 {len(active)} / 全 {len(rows)}）", ""]
    urgent = sorted([r for r in active if r["is_overdue"] or r["is_due_soon"]], key=sort_key)
    if urgent:
        lines.append("【いま動かすもの】")
        for r in urgent:
            mark = "超過" if r["is_overdue"] else "直近"
            lines.append(f"  [{mark} {r['due']}] {r.get('title_ja') or r['title']}")
            lines.append(f"      → {_next_action(r)}")
        lines.append("")
    stale = [r for r in active if r["is_stale"] and r not in urgent]
    if stale:
        lines.append("【停滞】")
        for r in sorted(stale, key=sort_key):
            lines.append(f"  [{r['days_since']}日 停滞] {r.get('title_ja') or r['title']}")
        lines.append("")
    lines.append("【進行中の一覧】")
    for r in sorted(active, key=sort_key):
        lines.append(
            f"  - {r.get('title_ja') or r['title']}"
            f" / {STATUS_LABELS.get(r['status'], r['status'])} / 期限 {r['due'] or '—'}"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("check", "status", "render"))
    ap.add_argument("--today", default=None, help="基準日 YYYY-MM-DD（既定: 今日）")
    ap.add_argument("--json", action="store_true", help="JSON で出力（status のみ）")
    ap.add_argument("--ledger", default=str(LEDGER))
    args = ap.parse_args(argv)

    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    data = load(Path(args.ledger))

    errors = validate(data)
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    if args.command == "check":
        print(f"OK: {len(data.get('projects') or [])} 件の台帳に問題はありません")
        return 0

    rows = enrich(data, today)
    if args.command == "status":
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            print(render_console(data, rows, today), end="")
        return 0

    STATUS_MD.parent.mkdir(parents=True, exist_ok=True)
    STATUS_MD.write_text(render_markdown(data, rows, today), encoding="utf-8")
    print(f"wrote {STATUS_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
