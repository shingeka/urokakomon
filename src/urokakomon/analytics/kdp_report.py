"""KDP 売上レポート(CSV/TSV)の取り込み.

KDP 管理画面 → レポート → 「ロイヤリティ推定」または「注文」から CSV をダウンロードし、
`uroka import-sales <ファイル>` で取り込む。列名は年・言語設定で揺れるため、
英語/日本語のどちらのヘッダーでも拾えるようにしてある。
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from ..store import Store
from ..util import get_logger

log = get_logger(__name__)

# 列名の候補（部分一致・大文字小文字無視）
COLUMN_HINTS: dict[str, list[str]] = {
    "date": ["royalty date", "order date", "date", "日付", "ロイヤリティ日"],
    "title": ["title", "書名", "タイトル"],
    "asin": ["asin", "isbn"],
    "marketplace": ["marketplace", "マーケットプレイス", "market"],
    "units": ["net units sold", "units sold", "net units", "販売部数", "純売上部数", "部数"],
    "kenp": ["kenp read", "kindle edition normalized pages", "kenp", "既読ページ"],
    "royalty": ["royalty", "ロイヤリティ", "royalties"],
    "currency": ["currency", "通貨"],
}


def _match_columns(header: list[str]) -> dict[str, int]:
    """ヘッダー行から列位置を推定する.

    「Royalty Date」が royalty 列と誤認される類の事故を防ぐため、
    完全一致 > 前方一致 > 部分一致 の順に採点し、確定した列は再利用しない。
    """
    lowered = [h.strip().lower() for h in header]
    found: dict[str, int] = {}
    used: set[int] = set()

    for field, hints in COLUMN_HINTS.items():
        best: tuple[int, int] | None = None   # (score, index)
        for i, col in enumerate(lowered):
            if i in used or not col:
                continue
            for rank, hint in enumerate(hints):
                if col == hint:
                    score = 300 - rank
                elif col.startswith(hint) or col.endswith(hint):
                    score = 200 - rank
                elif hint in col:
                    score = 100 - rank
                else:
                    continue
                # 「royalty date」を royalty 列と誤認しない
                if field != "date" and any(d in col for d in ("date", "日付")):
                    score -= 150
                if best is None or score > best[0]:
                    best = (score, i)
                break
        if best and best[0] > 0:
            found[field] = best[1]
            used.add(best[1])
    return found


def _num(value: str) -> float:
    if not value:
        return 0.0
    cleaned = re.sub(r"[^\d.\-]", "", value.replace(",", ""))
    try:
        return float(cleaned) if cleaned not in ("", "-", ".") else 0.0
    except ValueError:
        return 0.0


def _norm_date(value: str) -> str:
    value = (value or "").strip()
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", value)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", value)   # 米国式 MM/DD/YYYY
    if m:
        return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    m = re.search(r"(\d{4})[-/](\d{1,2})$", value)                # 月次
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-01"
    return value[:10]


def import_kdp_csv(store: Store, path: str | Path) -> dict[str, int]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"レポートが見つかりません: {p}")

    text = p.read_text(encoding="utf-8-sig", errors="replace")
    delimiter = "\t" if text.count("\t") > text.count(",") else ","
    reader = csv.reader(text.splitlines(), delimiter=delimiter)
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return {"imported": 0, "duplicated": 0, "skipped": 0}

    # ヘッダー行を探す（KDP の CSV は先頭に注釈行が入ることがある）
    header_idx, cols = 0, {}
    for i, row in enumerate(rows[:10]):
        candidate = _match_columns(row)
        if "date" in candidate and ("units" in candidate or "royalty" in candidate or "kenp" in candidate):
            header_idx, cols = i, candidate
            break
    if not cols:
        raise ValueError(
            f"列を認識できませんでした: {p}\n"
            "KDP の「ロイヤリティ推定」CSV をそのまま渡してください。")

    stats = {"imported": 0, "duplicated": 0, "skipped": 0}
    for row in rows[header_idx + 1:]:
        def cell(field: str) -> str:
            i = cols.get(field, -1)
            return row[i].strip() if 0 <= i < len(row) else ""

        date = _norm_date(cell("date"))
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            stats["skipped"] += 1
            continue
        record = {
            "date": date,
            "asin": cell("asin"),
            "title": cell("title"),
            "marketplace": cell("marketplace") or "Amazon.co.jp",
            "units": int(_num(cell("units"))),
            "kenp": int(_num(cell("kenp"))),
            "royalty": _num(cell("royalty")),
            "currency": cell("currency") or "JPY",
            "source_file": p.name,
        }
        if store.add_sale(record):
            stats["imported"] += 1
        else:
            stats["duplicated"] += 1

    log.info("売上を取り込み: 新規 %d / 重複 %d / 除外 %d",
             stats["imported"], stats["duplicated"], stats["skipped"])
    return stats
