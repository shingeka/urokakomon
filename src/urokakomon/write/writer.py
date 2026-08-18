"""執筆工程 — ブログ記事を「通読される本の章」に書き直す."""
from __future__ import annotations

import json

from ..llm import LLM
from ..prompts import render
from ..store import Store, json_load
from ..util import get_logger, truncate

log = get_logger(__name__)

MAX_SOURCE_CHARS = 24000  # 1章に投入する素材の上限


def _sources_block(store: Store, source_ids: str) -> str:
    parts: list[str] = []
    budget = MAX_SOURCE_CHARS
    for aid in [x for x in (source_ids or "").split(",") if x]:
        row = store.article(aid)
        if row is None:
            continue
        body = row["text"][: max(budget, 0)]
        budget -= len(body)
        parts.append(f"### 素材記事: {row['title']}（{row['published_at'] or '日付不明'}）\n{body}")
        if budget <= 0:
            break
    return "\n\n".join(parts) if parts else "（素材記事なし。この章は書き下ろし）"


def _toc(store: Store, book_id: str) -> str:
    return "\n".join(
        f"  第{c['idx']}章 {c['title']} — {c['summary']}" for c in store.chapters(book_id)
    )


def write_book(cfg, store: Store, llm: LLM, book_id: str, force: bool = False) -> dict[str, int]:
    book = store.book(book_id)
    if book is None:
        raise ValueError(f"書籍が見つかりません: {book_id}")
    plan = json_load(book["plan_json"])
    chapters = store.chapters(book_id)
    if not chapters:
        raise ValueError(f"章が登録されていません: {book_id}")

    tone = cfg.get("book.tone", "です・ます調")
    reader = plan.get("reader") or cfg.get("book.reader", "一般読者")
    concept = plan.get("concept", "")
    per_chapter = max(1200, int(cfg.get("book.target_chars", 30000)) // max(len(chapters), 1))

    stats = {"written": 0, "skipped": 0}
    context = ""
    for ch in chapters:
        if ch["text"] and not force:
            stats["skipped"] += 1
            context += f"第{ch['idx']}章「{ch['title']}」: {truncate(ch['text'], 200)}\n"
            continue
        prompt = render(
            "chapter",
            book_title=book["title"],
            concept=concept,
            reader=reader,
            tone=tone,
            chapter_no=ch["idx"],
            chapter_title=ch["title"],
            angle=ch["summary"],
            context=context or "（この章が最初の章です）",
            target_chars=per_chapter,
            sources=_sources_block(store, ch["source_ids"]),
        )
        text = llm.generate(prompt, label=f"chapter:{book_id}:{ch['idx']}")
        text = _cleanup(text, ch["title"])
        store.upsert_chapter(book_id, ch["idx"], title=ch["title"],
                             summary=ch["summary"], source_ids=ch["source_ids"], text=text)
        context += f"第{ch['idx']}章「{ch['title']}」: {truncate(text, 200)}\n"
        stats["written"] += 1
        log.info("第%d章「%s」を執筆（%d字）", ch["idx"], ch["title"], len(text))

    meta = json_load(book["meta_json"])
    toc = _toc(store, book_id)
    if force or not meta.get("preface"):
        meta["preface"] = llm.generate(
            render("frontmatter", part="まえがき", book_title=book["title"],
                   subtitle=book["subtitle"], concept=concept, reader=reader, tone=tone,
                   pen_name=cfg.pen_name, toc=toc,
                   instruction=(
                       "800〜1,200字のまえがきを書く。1) 読者が今どんな状況で本書を手に取ったかを言い当てる "
                       "2) 著者がなぜこれを書けるのか（素材の体験の範囲で。経歴を創作しない） "
                       "3) この本の読み方（通読/つまみ食いどちらでもよいなら明示） "
                       "4) 読み終えたときに何が変わるか。誇大な約束はしない。")),
            label=f"preface:{book_id}")
    if force or not meta.get("afterword"):
        cta = ""
        if cfg.get("book.include_cta", True):
            handle = cfg.get("marketing.x.handle", "")
            cta = (f" 最後に、続きの発信を {handle} で行っていること、"
                   "感想やレビューが次の本を作る力になることを、押し付けがましくない形で 3 行程度添える。"
                   ) if handle else " 最後に、感想やレビューが次の本を作る力になることを 2 行程度添える。"
        meta["afterword"] = llm.generate(
            render("frontmatter", part="あとがき", book_title=book["title"],
                   subtitle=book["subtitle"], concept=concept, reader=reader, tone=tone,
                   pen_name=cfg.pen_name, toc=toc,
                   instruction=("600〜900字のあとがきを書く。本文の要約の繰り返しにしない。"
                                "書き終えた今だから言えることを一つだけ書く。" + cta)),
            label=f"afterword:{book_id}")

    store.upsert_book(book_id, meta_json=json.dumps(meta, ensure_ascii=False), status="drafted")
    total = sum(len(c["text"] or "") for c in store.chapters(book_id))
    log.info("執筆完了: %s（本文 %d字 / 新規%d章・既存%d章）",
             book["title"], total, stats["written"], stats["skipped"])
    return stats


def _cleanup(text: str, chapter_title: str) -> str:
    """LLM が付けがちな前置き・重複見出しを落とす."""
    lines = text.strip().splitlines()
    while lines and (not lines[0].strip()
                     or lines[0].strip().lstrip("# ").strip() == chapter_title.strip()
                     or lines[0].strip().startswith("```")):
        lines.pop(0)
    while lines and (not lines[-1].strip() or lines[-1].strip().startswith("```")):
        lines.pop()
    return "\n".join(lines).strip()
