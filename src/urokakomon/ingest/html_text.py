"""外部依存なしの本文抽出（簡易 readability）.

HTML を軽量な DOM に組み立て、リンク密度の低い長文ブロックを本文とみなす。
はてなブログ / WordPress / note / 独自テーマのいずれでも実用的に動く。
"""
from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser

BLOCK_TAGS = {"p", "div", "section", "article", "br", "li", "tr", "blockquote", "pre",
              "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "figure"}
DROP_TAGS = {"script", "style", "noscript", "nav", "header", "footer", "aside",
             "form", "iframe", "svg", "button", "select", "template"}
HEADING_TAGS = {"h1": "#", "h2": "##", "h3": "###", "h4": "####", "h5": "#####", "h6": "######"}
VOID_TAGS = {"br", "img", "hr", "meta", "link", "input", "source", "col"}
CONTENT_HINT = re.compile(
    r"(entry-content|post-content|article-body|articlebody|entry-body|post-body|"
    r"note-common-styles|p-article|c-article|main-content|content-inner|markdown-body|rich-text)",
    re.I,
)
NOISE_HINT = re.compile(
    r"(comment|sidebar|widget|share|related|breadcrumb|pagination|banner|ad-|advert|"
    r"profile|author-box|footer|header|nav|menu|social|subscribe|recommend)", re.I,
)


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "Node | None"):
        self.tag = tag
        self.attrs = attrs
        self.children: list["Node | str"] = []
        self.parent = parent

    def text(self) -> str:
        parts: list[str] = []
        for ch in self.children:
            parts.append(ch if isinstance(ch, str) else ch.text())
        return "".join(parts)

    def walk(self):
        yield self
        for ch in self.children:
            if isinstance(ch, Node):
                yield from ch.walk()

    def ident(self) -> str:
        return f"{self.attrs.get('class', '')} {self.attrs.get('id', '')}"


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("root", {}, None)
        self.cur = self.root
        self.skip_depth = 0
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key in ("og:title", "og:description", "article:published_time",
                       "datepublished", "description", "twitter:title"):
                self.meta.setdefault(key, a.get("content", ""))
            return
        if tag == "time" and a.get("datetime"):
            self.meta.setdefault("time", a["datetime"])
        if self.skip_depth:
            if tag not in VOID_TAGS:
                self.skip_depth += 1
            return
        if tag in DROP_TAGS:
            self.skip_depth = 1
            return
        if tag in VOID_TAGS:
            self.cur.children.append(Node(tag, a, self.cur))
            return
        node = Node(tag, a, self.cur)
        self.cur.children.append(node)
        self.cur = node

    def handle_endtag(self, tag: str) -> None:
        if self.skip_depth:
            self.skip_depth -= 1
            return
        if tag in VOID_TAGS:
            return
        node = self.cur
        while node.parent is not None and node.tag != tag:
            node = node.parent
        if node.parent is not None:
            self.cur = node.parent

    def handle_data(self, data: str) -> None:
        if self.skip_depth or not data.strip():
            return
        self.cur.children.append(data)


def _link_len(node: Node) -> int:
    return sum(len(n.text()) for n in node.walk() if n.tag == "a")


def _score(node: Node) -> float:
    text_len = len(re.sub(r"\s+", "", node.text()))
    if text_len < 200:
        return -1.0
    link_ratio = _link_len(node) / max(text_len, 1)
    score = text_len * (1.0 - min(link_ratio, 1.0) * 1.5)
    ident = node.ident()
    if CONTENT_HINT.search(ident):
        score *= 2.0
    if NOISE_HINT.search(ident):
        score *= 0.3
    if node.tag == "article":
        score *= 1.5
    # 段落が多いほど本文らしい
    p_count = sum(1 for n in node.walk() if n.tag == "p")
    score += p_count * 30
    return score


def _render(node: Node) -> str:
    out: list[str] = []

    def rec(n: "Node | str") -> None:
        if isinstance(n, str):
            out.append(n)
            return
        if n.tag in HEADING_TAGS:
            out.append(f"\n\n{HEADING_TAGS[n.tag]} ")
            for ch in n.children:
                rec(ch)
            out.append("\n\n")
            return
        if n.tag == "li":
            out.append("\n- ")
            for ch in n.children:
                rec(ch)
            return
        if n.tag == "br":
            out.append("\n")
            return
        if n.tag in BLOCK_TAGS:
            out.append("\n\n")
            for ch in n.children:
                rec(ch)
            out.append("\n\n")
            return
        for ch in n.children:
            rec(ch)

    rec(node)
    text = unescape("".join(out))
    text = re.sub(r"[ \t　]+", " ", text)
    text = re.sub(r"\n\s*\n\s*(\n\s*)+", "\n\n", text)
    return text.strip()


def extract(html: str) -> tuple[str, str, str]:
    """(title, text, published_hint) を返す."""
    builder = _Builder()
    try:
        builder.feed(html)
    except Exception:  # noqa: BLE001 — 壊れたHTMLでも取れるところまで取る
        pass

    best: Node | None = None
    best_score = 0.0
    for node in builder.root.walk():
        if node.tag not in ("div", "article", "section", "main", "body", "td"):
            continue
        s = _score(node)
        if s > best_score:
            best, best_score = node, s

    text = _render(best) if best is not None else _render(builder.root)

    title = builder.meta.get("og:title") or builder.meta.get("twitter:title") or ""
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        if m:
            title = unescape(re.sub(r"\s+", " ", m.group(1))).strip()
    published = (builder.meta.get("article:published_time")
                 or builder.meta.get("datepublished")
                 or builder.meta.get("time") or "")
    return title.strip(), text, published.strip()
