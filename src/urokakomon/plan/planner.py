"""企画工程 — ブログ在庫を「一冊の約束」を持った本の企画に束ねる."""
from __future__ import annotations

import json
from typing import Any

from ..llm import LLM
from ..prompts import render
from ..store import Store
from ..util import get_logger, slugify, truncate

log = get_logger(__name__)

PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "books": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                    "concept": {"type": "string", "description": "一冊の約束（誰が何をできるようになるか）"},
                    "reader": {"type": "string"},
                    "why_it_sells": {"type": "string"},
                    "chapters": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "angle": {"type": "string", "description": "この章の役割・切り口"},
                                "article_ids": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["title", "angle", "article_ids"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["title", "subtitle", "concept", "reader", "why_it_sells", "chapters"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["books"],
    "additionalProperties": False,
}


def build_catalog(rows: list[Any], max_articles: int = 200) -> str:
    lines: list[str] = []
    for r in rows[:max_articles]:
        head = truncate(r["text"].replace("\n", " ").strip(), 90)
        used = " used" if r["used_in"] else ""
        lines.append(f"- {r['id'][:8]} / {r['chars']}字{used} / {r['title']} / {head}")
    return "\n".join(lines)


def _resolve_ids(short_ids: list[str], rows: list[Any]) -> list[str]:
    """LLM が返す 8 桁の短縮 id を実 id に戻す."""
    index = {r["id"][:8]: r["id"] for r in rows}
    out: list[str] = []
    for sid in short_ids:
        full = index.get(sid[:8])
        if full and full not in out:
            out.append(full)
    return out


def plan_books(cfg, store: Store, llm: LLM, want: int = 1) -> list[str]:
    """企画を立てて books/chapters テーブルに登録し、book_id のリストを返す."""
    min_chars = int(cfg.get("ingest.min_chars", 800))
    rows = store.articles(min_chars=min_chars)
    unused = [r for r in rows if not r["used_in"]]
    if len(unused) < 5:
        log.warning("未使用の記事が %d 本しかありません。先に `uroka ingest` を実行してください", len(unused))
        if not unused:
            return []

    cap = int(cfg.get("automation.max_books_per_month", 2))
    already = store.books_this_month()
    if already >= cap:
        log.warning("今月は既に %d 冊企画済み（上限 %d）。粗製濫造を避けるため中止します", already, cap)
        return []
    want = max(1, min(want, cap - already))

    series = cfg.get("book.series_name", "")
    prompt = render(
        "book_plan",
        want=want,
        reader=cfg.get("book.reader", "一般読者"),
        tone=cfg.get("book.tone", "です・ます調"),
        target_chars=cfg.get("book.target_chars", 30000),
        chapters_min=cfg.get("book.chapters_min", 5),
        chapters_max=cfg.get("book.chapters_max", 9),
        per_chapter=cfg.get("book.articles_per_chapter", 3),
        price=cfg.get("pricing.price", 500),
        series_note=f"- シリーズ: 「{series}」の一冊として位置づける" if series else "",
        catalog=build_catalog(rows),
    )

    data = llm.generate_json(prompt, PLAN_SCHEMA, label="book_plan", effort="high")
    created: list[str] = []

    for book in data.get("books", [])[:want]:
        title = (book.get("title") or "").strip()
        if not title:
            continue
        book_id = slugify(title)
        chapters = book.get("chapters") or []
        if len(chapters) < int(cfg.get("book.chapters_min", 5)):
            log.warning("章数が足りない企画のためスキップ: %s", title)
            continue

        used_ids: list[str] = []
        for i, ch in enumerate(chapters, start=1):
            ids = _resolve_ids(ch.get("article_ids") or [], rows)
            used_ids += ids
            store.upsert_chapter(book_id, i, title=ch.get("title", f"第{i}章"),
                                 summary=ch.get("angle", ""), source_ids=",".join(ids))

        store.upsert_book(
            book_id,
            title=title,
            subtitle=(book.get("subtitle") or "").strip(),
            status="planned",
            plan_json=json.dumps(book, ensure_ascii=False),
            price=int(cfg.get("pricing.price", 500)),
        )
        store.mark_used(used_ids, book_id)
        created.append(book_id)
        log.info("企画を登録: %s（%d章 / 素材%d本）", title, len(chapters), len(set(used_ids)))

    return created
