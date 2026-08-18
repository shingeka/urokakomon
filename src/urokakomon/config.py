"""config/company.yml を読み込んで、型のついた設定オブジェクトにする."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .util import ensure_dir, load_dotenv

DEFAULT_CONFIG_PATH = Path("config/company.yml")


@dataclass
class Source:
    name: str
    url: str
    feed: str = ""
    enabled: bool = True


@dataclass
class Config:
    raw: dict[str, Any] = field(default_factory=dict)
    path: Path = DEFAULT_CONFIG_PATH

    # --- 便利アクセサ -------------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def company_name(self) -> str:
        return self.get("company.name", "自動出版社")

    @property
    def pen_name(self) -> str:
        return self.get("company.pen_name", "著者")

    @property
    def sources(self) -> list[Source]:
        out: list[Source] = []
        for item in self.get("sources", []) or []:
            src = Source(
                name=item.get("name", ""),
                url=(item.get("url") or "").strip(),
                feed=(item.get("feed") or "").strip(),
                enabled=bool(item.get("enabled", True)),
            )
            if src.enabled and (src.url or src.feed):
                out.append(src)
        return out

    @property
    def data_dir(self) -> Path:
        return ensure_dir(self.get("paths.data_dir", "data"))

    @property
    def out_dir(self) -> Path:
        return ensure_dir(self.get("paths.out_dir", "out"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "company.sqlite3"

    @property
    def dry_run(self) -> bool:
        return bool(self.get("automation.dry_run", True))

    @property
    def model(self) -> str:
        return self.get("llm.model", "claude-opus-5")

    @property
    def effort(self) -> str:
        return self.get("llm.effort", "high")

    @property
    def max_tokens(self) -> int:
        return int(self.get("llm.max_tokens", 32000))


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> Config:
    load_dotenv()
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(
            f"設定ファイルが見つかりません: {p}\n"
            "`uroka init` を実行するか、config/company.yml を作成してください。"
        )
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return Config(raw=raw, path=p)
