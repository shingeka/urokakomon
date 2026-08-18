"""共通ユーティリティ."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9), "JST")

_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format=_LOG_FORMAT,
        stream=sys.stderr,
    )
    # HTTP ライブラリのログは煩いので抑制
    for noisy in ("urllib3", "httpx", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def now_jst() -> datetime:
    return datetime.now(JST)


def iso(dt: datetime) -> str:
    return dt.astimezone(JST).isoformat(timespec="seconds")


def parse_iso(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=JST)


def sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def slugify(text: str, max_len: int = 40) -> str:
    """日本語タイトルからファイル名に使える slug を作る（非ASCIIはハッシュに退避）."""
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", unicodedata.normalize("NFKC", text)).strip("-").lower()
    if len(ascii_part) >= 8:
        return ascii_part[:max_len]
    return f"book-{sha1(text)[:10]}"


def jp_len(text: str) -> int:
    """X の文字数カウント（全角1文字＝1、半角2文字＝1として概算）."""
    total = 0.0
    for ch in text:
        total += 1.0 if unicodedata.east_asian_width(ch) in ("F", "W", "A") else 0.5
    return int(total + 0.5)


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def load_dotenv(path: str | Path = ".env") -> None:
    """依存を増やさない最小 .env ローダ（既存の環境変数は上書きしない）."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"
