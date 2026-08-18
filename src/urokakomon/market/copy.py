"""販促コピー生成 — X ポスト / スレッド / ショート動画台本を作り、投稿キューに積む."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..llm import LLM
from ..prompts import render
from ..store import Store, json_load
from ..util import ensure_dir, get_logger, iso, jp_len, sha1, truncate
from .scheduler import next_slots, spread_weekly

log = get_logger(__name__)

X_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "singles": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "is_promo": {"type": "boolean"},
                    "topic": {"type": "string"},
                },
                "required": ["text", "is_promo", "topic"],
                "additionalProperties": False,
            },
        },
        "thread": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["singles", "thread"],
    "additionalProperties": False,
}

SHORTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "hook": {"type": "string"},
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "caption": {"type": "string", "description": "画面に出す文字（全角22字×2行以内）"},
                    "narration": {"type": "string"},
                    "seconds": {"type": "number"},
                },
                "required": ["caption", "narration", "seconds"],
                "additionalProperties": False,
            },
        },
        "caption": {"type": "string", "description": "YouTube 説明欄"},
    },
    "required": ["title", "hook", "scenes", "caption"],
    "additionalProperties": False,
}


def _book_context(store: Store, book_id: str) -> tuple[Any, dict, str, str]:
    book = store.book(book_id)
    if book is None:
        raise ValueError(f"書籍が見つかりません: {book_id}")
    plan = json_load(book["plan_json"])
    chapters = store.chapters(book_id)
    toc = "\n".join(f"  第{c['idx']}章 {c['title']} — {truncate(c['summary'], 60)}" for c in chapters)
    excerpt = "\n\n".join(truncate((c["text"] or ""), 700) for c in chapters[:4])
    return book, plan, toc, excerpt


def book_link(cfg, store: Store, book_id: str) -> str:
    book = store.book(book_id)
    asin = (book["asin"] if book else "") or ""
    if asin:
        return f"https://www.amazon.co.jp/dp/{asin}"
    log.warning("ASIN が未登録です。出版後に `uroka published %s <ASIN>` を実行してください"
                "（このままだと販促文に販売リンクが入りません）", book_id)
    return "（出版後に Amazon の商品URLを books.asin に登録してください）"


# ----------------------------------------------------------------------
def generate_x_campaign(cfg, store: Store, llm: LLM, book_id: str,
                        singles: int = 10, queue: bool = True) -> dict[str, Any]:
    """X 用の単発ポストとスレッドを作り、投稿キューに積む."""
    book, plan, toc, excerpt = _book_context(store, book_id)
    max_chars = int(cfg.get("marketing.x.max_chars", 140))
    thread_len = 7

    data = llm.generate_json(
        render("x_posts", book_title=book["title"], concept=plan.get("concept", ""),
               reader=plan.get("reader", ""), toc=toc, excerpt=excerpt,
               link=book_link(cfg, store, book_id),
               handle=cfg.get("marketing.x.handle", ""),
               singles=singles, max_chars=max_chars, thread_len=thread_len),
        X_SCHEMA, label=f"x_posts:{book_id}")

    posts = [p for p in data.get("singles", []) if p.get("text")]
    for p in posts:
        if jp_len(p["text"]) > max_chars:
            log.warning("字数超過のため短縮します（%d字）: %s", jp_len(p["text"]), truncate(p["text"], 40))
            p["text"] = _shorten(p["text"], max_chars)

    out_dir = ensure_dir(Path(cfg.out_dir) / book_id / "marketing")
    (out_dir / "x_posts.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    if not queue:
        return data

    hours = cfg.get("marketing.x.post_hours_jst", [7, 12, 21])
    slots = next_slots(hours, len(posts))
    queued = 0
    for post, when in zip(posts, slots):
        pid = store.queue_post(
            book_id=book_id, channel="x", kind="single", body=post["text"],
            scheduled_at=iso(when), dedup_key=f"x:{sha1(post['text'])[:16]}")
        queued += 1 if pid else 0

    if cfg.get("marketing.x.thread_per_book", True) and data.get("thread"):
        thread = [t for t in data["thread"] if t.strip()]
        body = "\n---\n".join(thread)   # 投稿時に分割してスレッドにする
        when = next_slots(hours, len(posts) + 1)[-1]   # 単発と同じ枠にぶつけない
        if store.queue_post(book_id=book_id, channel="x", kind="thread", body=body,
                            scheduled_at=iso(when), dedup_key=f"xth:{sha1(body)[:16]}"):
            queued += 1

    log.info("X 販促を生成: 単発 %d 本 / スレッド %d 本 → キュー登録 %d 件",
             len(posts), 1 if data.get("thread") else 0, queued)
    return data


def _shorten(text: str, max_chars: int) -> str:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    while lines and jp_len("\n".join(lines)) > max_chars:
        lines.pop()
    out = "\n".join(lines) if lines else text
    while jp_len(out) > max_chars:
        out = out[:-1]
    return out


# ----------------------------------------------------------------------
def generate_shorts(cfg, store: Store, llm: LLM, book_id: str, count: int = 1,
                    queue: bool = True) -> list[dict[str, Any]]:
    """YouTube ショートの台本を作り、動画素材を書き出してキューに積む."""
    from .shorts import render_short  # 循環 import 回避

    book, plan, toc, excerpt = _book_context(store, book_id)
    chapters = store.chapters(book_id)
    duration = int(cfg.get("marketing.youtube.duration_sec", 45))

    scripts: list[dict[str, Any]] = []
    out_dir = ensure_dir(Path(cfg.out_dir) / book_id / "shorts")

    for i in range(count):
        chapter = chapters[i % len(chapters)] if chapters else None
        topic = f"第{chapter['idx']}章「{chapter['title']}」：{chapter['summary']}" if chapter else \
                plan.get("concept", book["title"])
        chunk = truncate((chapter["text"] if chapter else excerpt) or excerpt, 2500)
        script = llm.generate_json(
            render("shorts_script", duration=duration, book_title=book["title"],
                   concept=plan.get("concept", ""), reader=plan.get("reader", ""),
                   topic=topic, excerpt=chunk),
            SHORTS_SCHEMA, label=f"shorts:{book_id}:{i+1}")
        script["book_id"] = book_id
        script["index"] = i + 1
        path = out_dir / f"short_{i+1:02d}.json"
        path.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
        video = render_short(cfg, script, out_dir / f"short_{i+1:02d}")
        script["video_path"] = str(video) if video else ""
        scripts.append(script)
        log.info("ショート台本を生成: %s（%d場面）%s", script.get("title", ""),
                 len(script.get("scenes", [])), "→ 動画化済み" if video else "→ 動画は手動書き出し")

    if queue:
        hours = cfg.get("marketing.youtube.upload_hours_jst", [19])
        per_week = int(cfg.get("marketing.youtube.shorts_per_week", 4))
        slots = spread_weekly(hours, per_week, weeks=max(1, count // max(per_week, 1) + 1))
        link = book_link(cfg, store, book_id)
        for script, when in zip(scripts, slots):
            desc = f"{script.get('caption', '')}\n\n▼ 続きは本で\n{link}"
            store.queue_post(
                book_id=book_id, channel="youtube", kind="short",
                body=json.dumps({"title": script.get("title", book["title"]),
                                 "description": desc}, ensure_ascii=False),
                media_path=script.get("video_path", ""),
                scheduled_at=iso(when),
                dedup_key=f"yt:{sha1(script.get('title', '') + str(script['index']))[:16]}")
    return scripts
