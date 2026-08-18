"""prompts/*.md を読み込むローダ.

プロンプトは「編集方針」そのもの。プログラマでなくても直せるよう
Python コードから切り離して prompts/ に置いてある。
置換は $変数 形式（JSON の波括弧と衝突しないため）。
"""
from __future__ import annotations

from pathlib import Path
from string import Template

_CANDIDATES = [
    Path(__file__).resolve().parents[2] / "prompts",   # リポジトリを直接使う場合
    Path.cwd() / "prompts",                            # インストール済みパッケージ + 作業ディレクトリ
]


def prompt_dir() -> Path:
    for cand in _CANDIDATES:
        if cand.is_dir():
            return cand
    return _CANDIDATES[0]


def render(name: str, **kwargs: object) -> str:
    path = prompt_dir() / f"{name}.md"
    if not path.exists():
        raise FileNotFoundError(f"プロンプトが見つかりません: {path}")
    return Template(path.read_text(encoding="utf-8")).safe_substitute(
        {k: ("" if v is None else str(v)) for k, v in kwargs.items()}
    )
