"""仕入れ工程 — 自分の過去ブログを丸ごと在庫化する.

RSS/Atom を自動探索し、無ければ sitemap.xml から記事URLを集める。
本文は html_text.extract() で抽出し、SQLite に保存する。
"""
from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

from ..store import Store
from ..util import get_logger, iso, now_jst, sha1
from .html_text import extract

log = get_logger(__name__)

FEED_CANDIDATES = [
    "feed", "feed/", "rss", "rss.xml", "index.xml", "atom.xml",
    "feed/atom", "?feed=rss2", "rss/", "feeds/posts/default",
]
NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "dc": "http://purl.org/dc/elements/1.1/",
}


@dataclass
class Entry:
    url: str
    title: str = ""
    published: str = ""
    body_html: str = ""


class Fetcher:
    def __init__(self, user_agent: str, interval: float = 1.5, timeout: int = 20):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = user_agent
        self.interval = interval
        self.timeout = timeout
        self._last = 0.0
        self._robots: dict[str, RobotFileParser] = {}
        self.user_agent = user_agent

    def allowed(self, url: str) -> bool:
        """robots.txt を尊重する（自分のブログでも作法は守る）."""
        parsed = urlparse(url)
        root = f"{parsed.scheme}://{parsed.netloc}"
        rp = self._robots.get(root)
        if rp is None:
            rp = RobotFileParser()
            rp.set_url(urljoin(root, "/robots.txt"))
            try:
                rp.read()
            except Exception:  # noqa: BLE001 — robots が無い/取れない場合は許可扱い
                rp.parse([])
            self._robots[root] = rp
        try:
            return rp.can_fetch(self.user_agent, url)
        except Exception:  # noqa: BLE001
            return True

    def get(self, url: str) -> str | None:
        if not self.allowed(url):
            log.warning("robots.txt により取得しません: %s", url)
            return None
        wait = self.interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.session.get(url, timeout=self.timeout)
            self._last = time.monotonic()
            if r.status_code >= 400:
                log.warning("取得失敗 %s: HTTP %s", url, r.status_code)
                return None
            if not r.encoding or r.encoding.lower() == "iso-8859-1":
                r.encoding = r.apparent_encoding or "utf-8"
            return r.text
        except requests.RequestException as e:
            log.warning("取得失敗 %s: %s", url, e)
            return None


# ----------------------------------------------------------------------
def discover_feed(fetcher: Fetcher, site_url: str) -> str:
    """HTML の <link rel=alternate> と定番パスからフィードURLを探す."""
    html = fetcher.get(site_url)
    if html:
        for m in re.finditer(r"<link[^>]+>", html, re.I):
            tag = m.group(0)
            if "alternate" not in tag.lower():
                continue
            if not re.search(r'type=["\']application/(rss|atom)\+xml', tag, re.I):
                continue
            href = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
            if href:
                url = urljoin(site_url, href.group(1))
                log.info("フィードを発見: %s", url)
                return url
    for cand in FEED_CANDIDATES:
        url = urljoin(site_url.rstrip("/") + "/", cand)
        body = fetcher.get(url)
        if body and ("<rss" in body[:2000].lower() or "<feed" in body[:2000].lower()):
            log.info("フィードを発見: %s", url)
            return url
    return ""


def parse_feed(xml_text: str) -> list[Entry]:
    try:
        root = ET.fromstring(xml_text.encode("utf-8", "ignore"))
    except ET.ParseError as e:
        log.warning("フィードの解析に失敗: %s", e)
        return []

    entries: list[Entry] = []
    # RSS 2.0
    for item in root.iter("item"):
        link = (item.findtext("link") or "").strip()
        if not link:
            continue
        entries.append(Entry(
            url=link,
            title=(item.findtext("title") or "").strip(),
            published=(item.findtext("pubDate") or item.findtext("dc:date", namespaces=NS) or "").strip(),
            body_html=(item.findtext("content:encoded", namespaces=NS)
                       or item.findtext("description") or ""),
        ))
    # Atom
    for item in root.iter(f"{{{NS['atom']}}}entry"):
        link = ""
        for ln in item.findall(f"{{{NS['atom']}}}link"):
            rel = ln.get("rel", "alternate")
            if rel == "alternate" and ln.get("href"):
                link = ln.get("href", "")
                break
        if not link:
            continue
        content = item.find(f"{{{NS['atom']}}}content")
        summary = item.find(f"{{{NS['atom']}}}summary")
        entries.append(Entry(
            url=link,
            title=(item.findtext(f"{{{NS['atom']}}}title") or "").strip(),
            published=(item.findtext(f"{{{NS['atom']}}}published")
                       or item.findtext(f"{{{NS['atom']}}}updated") or "").strip(),
            body_html=(content.text if content is not None and content.text else
                       (summary.text if summary is not None and summary.text else "")),
        ))
    return entries


def parse_sitemap(fetcher: Fetcher, site_url: str, limit: int = 500) -> list[Entry]:
    """フィードが無い/古い記事が落ちている場合の保険."""
    urls: list[Entry] = []
    queue = [urljoin(site_url.rstrip("/") + "/", "sitemap.xml")]
    seen: set[str] = set()
    while queue and len(urls) < limit:
        sm = queue.pop(0)
        if sm in seen:
            continue
        seen.add(sm)
        body = fetcher.get(sm)
        if not body:
            continue
        try:
            root = ET.fromstring(body.encode("utf-8", "ignore"))
        except ET.ParseError:
            continue
        for node in root.iter(f"{{{NS['sm']}}}sitemap"):
            loc = node.findtext(f"{{{NS['sm']}}}loc")
            if loc:
                queue.append(loc.strip())
        for node in root.iter(f"{{{NS['sm']}}}url"):
            loc = node.findtext(f"{{{NS['sm']}}}loc")
            if not loc:
                continue
            lastmod = node.findtext(f"{{{NS['sm']}}}lastmod") or ""
            urls.append(Entry(url=loc.strip(), published=lastmod.strip()))
    return urls[:limit]


def normalize_date(raw: str) -> str:
    if not raw:
        return ""
    raw = raw.strip()
    fmts = ["%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
            "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"]
    for f in fmts:
        try:
            return datetime.strptime(raw, f).strftime("%Y-%m-%d")
        except ValueError:
            continue
    m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", raw)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return ""


# ----------------------------------------------------------------------
def ingest_all(cfg, store: Store) -> dict[str, int]:
    """設定された全ブログを取り込み、{new, updated, skipped} を返す."""
    ua = cfg.get("ingest.user_agent", "urokakomon-bot/0.1")
    fetcher = Fetcher(ua, float(cfg.get("ingest.request_interval_sec", 1.5)))
    max_articles = int(cfg.get("ingest.max_articles", 500))
    min_chars = int(cfg.get("ingest.min_chars", 800))

    stats = {"new": 0, "updated": 0, "skipped": 0}
    sources = cfg.sources
    if not sources:
        log.error("config/company.yml の sources にブログURLが設定されていません")
        return stats

    for src in sources:
        feed_url = src.feed or (discover_feed(fetcher, src.url) if src.url else "")
        entries: list[Entry] = []
        if feed_url:
            body = fetcher.get(feed_url)
            if body:
                entries = parse_feed(body)
                log.info("[%s] フィードから %d 件", src.name, len(entries))
        if len(entries) < 5 and src.url:
            extra = parse_sitemap(fetcher, src.url, max_articles)
            known = {e.url for e in entries}
            entries += [e for e in extra if e.url not in known]
            log.info("[%s] sitemap 併用で計 %d 件", src.name, len(entries))

        for entry in entries[:max_articles]:
            title, text, published = entry.title, "", entry.published
            if entry.body_html and len(re.sub(r"<[^>]+>", "", entry.body_html)) > min_chars:
                t2, text, pub2 = extract(entry.body_html)
                title = title or t2
                published = published or pub2
            if len(text) < min_chars:
                html = fetcher.get(entry.url)
                if not html:
                    stats["skipped"] += 1
                    continue
                t2, text, pub2 = extract(html)
                title = title or t2
                published = published or pub2
            if len(text) < min_chars:
                log.debug("短すぎるので除外 (%d字): %s", len(text), entry.url)
                stats["skipped"] += 1
                continue

            row = {
                "id": sha1(entry.url),
                "source": src.name,
                "url": entry.url,
                "title": (title or entry.url)[:300],
                "published_at": normalize_date(published),
                "text": text,
                "chars": len(text),
                "fetched_at": iso(now_jst()),
            }
            if store.upsert_article(row):
                stats["new"] += 1
            else:
                stats["updated"] += 1

    log.info("仕入れ完了: 新規 %d / 更新 %d / 除外 %d", stats["new"], stats["updated"], stats["skipped"])
    return stats
