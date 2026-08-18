"""SQLite による会社の台帳（記事在庫・書籍・投稿キュー・売上・コスト）."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from .util import iso, now_jst

SCHEMA = """
PRAGMA journal_mode=WAL;

-- 仕入れた記事（ブログ資産）
CREATE TABLE IF NOT EXISTS articles (
    id            TEXT PRIMARY KEY,      -- sha1(url)
    source        TEXT NOT NULL,
    url           TEXT NOT NULL UNIQUE,
    title         TEXT NOT NULL,
    published_at  TEXT,
    text          TEXT NOT NULL,
    chars         INTEGER NOT NULL,
    tags          TEXT DEFAULT '',
    fetched_at    TEXT NOT NULL,
    used_in       TEXT DEFAULT ''        -- 使われた書籍IDのカンマ区切り
);
CREATE INDEX IF NOT EXISTS idx_articles_chars ON articles(chars);

-- 書籍（商品）
CREATE TABLE IF NOT EXISTS books (
    id            TEXT PRIMARY KEY,      -- slug
    title         TEXT NOT NULL,
    subtitle      TEXT DEFAULT '',
    status        TEXT NOT NULL,         -- planned/drafted/built/review/published/retired
    plan_json     TEXT NOT NULL DEFAULT '{}',
    meta_json     TEXT NOT NULL DEFAULT '{}',
    epub_path     TEXT DEFAULT '',
    cover_path    TEXT DEFAULT '',
    asin          TEXT DEFAULT '',
    price         INTEGER DEFAULT 0,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    published_at  TEXT DEFAULT ''
);

-- 章（原稿）
CREATE TABLE IF NOT EXISTS chapters (
    book_id       TEXT NOT NULL,
    idx           INTEGER NOT NULL,
    title         TEXT NOT NULL,
    summary       TEXT DEFAULT '',
    source_ids    TEXT DEFAULT '',
    text          TEXT DEFAULT '',
    chars         INTEGER DEFAULT 0,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (book_id, idx)
);

-- 販促投稿キュー（X / YouTube ショート）
CREATE TABLE IF NOT EXISTS posts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id       TEXT DEFAULT '',
    channel       TEXT NOT NULL,         -- x / youtube
    kind          TEXT NOT NULL,         -- single / thread / short
    body          TEXT NOT NULL,
    media_path    TEXT DEFAULT '',
    scheduled_at  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'queued',  -- queued/posted/failed/skipped
    external_id   TEXT DEFAULT '',
    error         TEXT DEFAULT '',
    created_at    TEXT NOT NULL,
    posted_at     TEXT DEFAULT '',
    dedup_key     TEXT DEFAULT '' UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_posts_due ON posts(status, scheduled_at);

-- KDP 売上（レポートCSVの取り込み結果）
CREATE TABLE IF NOT EXISTS sales (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    date          TEXT NOT NULL,
    asin          TEXT DEFAULT '',
    title         TEXT DEFAULT '',
    marketplace   TEXT DEFAULT '',
    units         INTEGER DEFAULT 0,
    kenp          INTEGER DEFAULT 0,
    royalty       REAL DEFAULT 0,
    currency      TEXT DEFAULT 'JPY',
    source_file   TEXT DEFAULT '',
    UNIQUE(date, asin, marketplace, source_file)
);

-- LLM 利用コスト（暴走防止の要）
CREATE TABLE IF NOT EXISTS costs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    date          TEXT NOT NULL,
    model         TEXT NOT NULL,
    input_tokens  INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    usd           REAL DEFAULT 0,
    label         TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_costs_date ON costs(date);

-- 実行ログ
CREATE TABLE IF NOT EXISTS runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    command       TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    finished_at   TEXT DEFAULT '',
    status        TEXT DEFAULT 'running',
    note          TEXT DEFAULT ''
);
"""


class Store:
    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ---------------- articles ----------------
    def upsert_article(self, row: dict[str, Any]) -> bool:
        """新規なら True。既存 URL は本文だけ更新する."""
        with self.tx() as c:
            cur = c.execute("SELECT id FROM articles WHERE id=?", (row["id"],))
            exists = cur.fetchone() is not None
            c.execute(
                """INSERT INTO articles (id, source, url, title, published_at, text, chars, tags, fetched_at)
                   VALUES (:id, :source, :url, :title, :published_at, :text, :chars, :tags, :fetched_at)
                   ON CONFLICT(id) DO UPDATE SET
                     title=excluded.title, text=excluded.text, chars=excluded.chars,
                     published_at=excluded.published_at, fetched_at=excluded.fetched_at""",
                {**{"tags": ""}, **row},
            )
        return not exists

    def articles(self, min_chars: int = 0, unused_only: bool = False, limit: int = 0) -> list[sqlite3.Row]:
        q = "SELECT * FROM articles WHERE chars >= ?"
        params: list[Any] = [min_chars]
        if unused_only:
            q += " AND used_in = ''"
        q += " ORDER BY COALESCE(published_at,''), id"
        if limit:
            q += f" LIMIT {int(limit)}"
        return list(self.conn.execute(q, params))

    def article(self, article_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM articles WHERE id=?", (article_id,)).fetchone()

    def mark_used(self, article_ids: Iterable[str], book_id: str) -> None:
        with self.tx() as c:
            for aid in article_ids:
                row = c.execute("SELECT used_in FROM articles WHERE id=?", (aid,)).fetchone()
                if row is None:
                    continue
                used = [x for x in (row["used_in"] or "").split(",") if x]
                if book_id not in used:
                    used.append(book_id)
                c.execute("UPDATE articles SET used_in=? WHERE id=?", (",".join(used), aid))

    # ---------------- books ----------------
    def upsert_book(self, book_id: str, **fields: Any) -> None:
        now = iso(now_jst())
        with self.tx() as c:
            exists = c.execute("SELECT id FROM books WHERE id=?", (book_id,)).fetchone()
            if exists:
                if not fields:
                    return
                sets = ", ".join(f"{k}=:{k}" for k in fields)
                c.execute(
                    f"UPDATE books SET {sets}, updated_at=:updated_at WHERE id=:id",
                    {**fields, "id": book_id, "updated_at": now},
                )
            else:
                base = {
                    "id": book_id,
                    "title": fields.pop("title", book_id),
                    "subtitle": fields.pop("subtitle", ""),
                    "status": fields.pop("status", "planned"),
                    "plan_json": fields.pop("plan_json", "{}"),
                    "meta_json": fields.pop("meta_json", "{}"),
                    "epub_path": fields.pop("epub_path", ""),
                    "cover_path": fields.pop("cover_path", ""),
                    "asin": fields.pop("asin", ""),
                    "price": fields.pop("price", 0),
                    "created_at": now,
                    "updated_at": now,
                    "published_at": fields.pop("published_at", ""),
                }
                c.execute(
                    """INSERT INTO books (id,title,subtitle,status,plan_json,meta_json,epub_path,
                                          cover_path,asin,price,created_at,updated_at,published_at)
                       VALUES (:id,:title,:subtitle,:status,:plan_json,:meta_json,:epub_path,
                               :cover_path,:asin,:price,:created_at,:updated_at,:published_at)""",
                    base,
                )

    def book(self, book_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()

    def books(self, status: str | None = None) -> list[sqlite3.Row]:
        if status:
            return list(self.conn.execute("SELECT * FROM books WHERE status=? ORDER BY created_at", (status,)))
        return list(self.conn.execute("SELECT * FROM books ORDER BY created_at"))

    def books_this_month(self) -> int:
        ym = now_jst().strftime("%Y-%m")
        row = self.conn.execute(
            "SELECT COUNT(*) n FROM books WHERE substr(created_at,1,7)=?", (ym,)
        ).fetchone()
        return int(row["n"])

    # ---------------- chapters ----------------
    def upsert_chapter(self, book_id: str, idx: int, **fields: Any) -> None:
        now = iso(now_jst())
        payload = {
            "book_id": book_id,
            "idx": idx,
            "title": fields.get("title", ""),
            "summary": fields.get("summary", ""),
            "source_ids": fields.get("source_ids", ""),
            "text": fields.get("text", ""),
            "chars": len(fields.get("text", "") or ""),
            "updated_at": now,
        }
        with self.tx() as c:
            c.execute(
                """INSERT INTO chapters (book_id,idx,title,summary,source_ids,text,chars,updated_at)
                   VALUES (:book_id,:idx,:title,:summary,:source_ids,:text,:chars,:updated_at)
                   ON CONFLICT(book_id,idx) DO UPDATE SET
                     title=excluded.title, summary=excluded.summary, source_ids=excluded.source_ids,
                     text=CASE WHEN excluded.text != '' THEN excluded.text ELSE chapters.text END,
                     chars=CASE WHEN excluded.text != '' THEN excluded.chars ELSE chapters.chars END,
                     updated_at=excluded.updated_at""",
                payload,
            )

    def chapters(self, book_id: str) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM chapters WHERE book_id=? ORDER BY idx", (book_id,)))

    # ---------------- posts ----------------
    def queue_post(self, **row: Any) -> int | None:
        """dedup_key が既にあれば挿入しない（重複投稿の防止）."""
        row.setdefault("created_at", iso(now_jst()))
        row.setdefault("status", "queued")
        row.setdefault("book_id", "")
        row.setdefault("media_path", "")
        row.setdefault("dedup_key", "")
        with self.tx() as c:
            if row["dedup_key"]:
                dup = c.execute("SELECT id FROM posts WHERE dedup_key=?", (row["dedup_key"],)).fetchone()
                if dup:
                    return None
            cur = c.execute(
                """INSERT INTO posts (book_id, channel, kind, body, media_path, scheduled_at,
                                      status, created_at, dedup_key)
                   VALUES (:book_id,:channel,:kind,:body,:media_path,:scheduled_at,
                           :status,:created_at,:dedup_key)""",
                row,
            )
            return int(cur.lastrowid)

    def due_posts(self, now_iso: str, channel: str | None = None, limit: int = 20) -> list[sqlite3.Row]:
        q = "SELECT * FROM posts WHERE status='queued' AND scheduled_at <= ?"
        params: list[Any] = [now_iso]
        if channel:
            q += " AND channel=?"
            params.append(channel)
        q += " ORDER BY scheduled_at LIMIT ?"
        params.append(limit)
        return list(self.conn.execute(q, params))

    def queued_posts(self, channel: str | None = None) -> list[sqlite3.Row]:
        q = "SELECT * FROM posts WHERE status='queued'"
        params: list[Any] = []
        if channel:
            q += " AND channel=?"
            params.append(channel)
        return list(self.conn.execute(q + " ORDER BY scheduled_at", params))

    def update_post(self, post_id: int, **fields: Any) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k}=:{k}" for k in fields)
        with self.tx() as c:
            c.execute(f"UPDATE posts SET {sets} WHERE id=:id", {**fields, "id": post_id})

    # ---------------- sales / costs / runs ----------------
    def add_sale(self, row: dict[str, Any]) -> bool:
        with self.tx() as c:
            try:
                c.execute(
                    """INSERT INTO sales (date,asin,title,marketplace,units,kenp,royalty,currency,source_file)
                       VALUES (:date,:asin,:title,:marketplace,:units,:kenp,:royalty,:currency,:source_file)""",
                    row,
                )
                return True
            except sqlite3.IntegrityError:
                return False

    def sales(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM sales ORDER BY date"))

    def add_cost(self, model: str, input_tokens: int, output_tokens: int, usd: float, label: str = "") -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO costs (date,model,input_tokens,output_tokens,usd,label) VALUES (?,?,?,?,?,?)",
                (now_jst().strftime("%Y-%m-%d"), model, input_tokens, output_tokens, usd, label),
            )

    def cost_today(self) -> float:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(usd),0) s FROM costs WHERE date=?", (now_jst().strftime("%Y-%m-%d"),)
        ).fetchone()
        return float(row["s"])

    def start_run(self, command: str) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO runs (command, started_at) VALUES (?,?)", (command, iso(now_jst()))
            )
            return int(cur.lastrowid)

    def finish_run(self, run_id: int, status: str, note: str = "") -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE runs SET finished_at=?, status=?, note=? WHERE id=?",
                (iso(now_jst()), status, note[:2000], run_id),
            )


def json_load(text: str | None) -> dict[str, Any]:
    try:
        return json.loads(text or "{}")
    except json.JSONDecodeError:
        return {}
