"""Claude (Anthropic Messages API) クライアント — 原稿・販促コピーの生成エンジン."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

from .util import get_logger

log = get_logger(__name__)

# $/1M トークン（コスト上限チェック用の概算表）
PRICING_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
    "claude-fable-5": (10.0, 50.0),
}

# 会社の「編集方針」。全リクエストで共通＝プロンプトキャッシュが効く位置に置く。
HOUSE_STYLE = """あなたは日本の Kindle 個人出版レーベルの敏腕編集者兼ゴーストライターです。
素材は著者本人が過去に書いたブログ記事です（著作権は著者にあります）。

守るべき編集方針:
- ブログの「地の声」を残す。無理に格調高くしない。著者の言い回し・比喩・失敗談は宝。
- 事実を捏造しない。素材に無い数字・出典・体験を足さない。曖昧なら書かない。
- 一般論の水増しをしない。読者が金を払う価値は「その人にしか書けない具体」にある。
- 冒頭3行で「この章を読むと何が変わるか」を示す。Kindleは冒頭で離脱される。
- 見出しは検索語ではなく、読者の悩みの言葉で書く。
- 出力は指示された形式だけを返す。前置き・後書き・自己言及は書かない。"""


class LLMError(RuntimeError):
    pass


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def usd(self, model: str) -> float:
        pin, pout = PRICING_USD_PER_MTOK.get(model, (5.0, 25.0))
        return self.input_tokens / 1e6 * pin + self.output_tokens / 1e6 * pout


class LLM:
    """Messages API の薄いラッパ。

    - 長文生成のため常にストリーミング（HTTP タイムアウト回避）
    - adaptive thinking（Claude Opus 5 の既定）＋ effort で深さを制御
    - 構造化出力が必要なときは JSON Schema を渡す
    - UROKA_LLM_STUB=1 で API を呼ばないスタブ動作（テスト・デモ用）
    """

    def __init__(self, model: str = "claude-opus-5", effort: str = "high",
                 max_tokens: int = 32000, store: Any = None, daily_budget_usd: float = 0.0):
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.store = store
        self.daily_budget_usd = daily_budget_usd
        self.stub = os.environ.get("UROKA_LLM_STUB") == "1"
        self._client = None

    # ------------------------------------------------------------------
    @property
    def client(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError as e:  # pragma: no cover
                raise LLMError("anthropic パッケージが必要です: pip install anthropic") from e
            self._client = anthropic.Anthropic()
        return self._client

    def _check_budget(self, label: str) -> None:
        if not (self.store and self.daily_budget_usd):
            return
        spent = self.store.cost_today()
        if spent >= self.daily_budget_usd:
            raise LLMError(
                f"本日の LLM 予算 ${self.daily_budget_usd:.2f} を使い切りました"
                f"（現在 ${spent:.2f}）。停止します [{label}]"
            )

    def _record(self, usage: Usage, label: str) -> None:
        if self.store:
            self.store.add_cost(self.model, usage.input_tokens, usage.output_tokens,
                                usage.usd(self.model), label)

    # ------------------------------------------------------------------
    def generate(self, prompt: str, *, system: str = HOUSE_STYLE, max_tokens: int | None = None,
                 effort: str | None = None, label: str = "") -> str:
        """自由文を生成して本文テキストを返す."""
        if self.stub:
            return _stub_text(prompt)
        self._check_budget(label)
        msg = self._call(prompt, system=system, max_tokens=max_tokens, effort=effort,
                         schema=None, label=label)
        return "\n".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()

    def generate_json(self, prompt: str, schema: dict[str, Any], *, system: str = HOUSE_STYLE,
                      max_tokens: int | None = None, effort: str | None = None,
                      label: str = "") -> dict[str, Any]:
        """JSON Schema に従う構造化出力を返す."""
        if self.stub:
            return _stub_json(schema, prompt)
        self._check_budget(label)
        msg = self._call(prompt, system=system, max_tokens=max_tokens, effort=effort,
                         schema=schema, label=label)
        text = next((b.text for b in msg.content if getattr(b, "type", "") == "text"), "")
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise LLMError(f"構造化出力の JSON パースに失敗しました: {text[:300]}") from e

    # ------------------------------------------------------------------
    def _call(self, prompt: str, *, system: str, max_tokens: int | None,
              effort: str | None, schema: dict[str, Any] | None, label: str):
        output_config: dict[str, Any] = {"effort": effort or self.effort}
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}

        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens or self.max_tokens,
            # 会社の編集方針は不変なのでキャッシュさせる（トークン代の節約）
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": prompt}],
            "thinking": {"type": "adaptive"},
            "output_config": output_config,
        }

        msg = self._stream(params, fallbacks=True)
        stop = getattr(msg, "stop_reason", None)
        if stop == "refusal":
            detail = getattr(msg, "stop_details", None)
            raise LLMError(f"モデルが生成を拒否しました（category={getattr(detail, 'category', None)}）")
        if stop == "max_tokens":
            log.warning("max_tokens に到達しました。出力が途中で切れている可能性があります [%s]", label)

        u = getattr(msg, "usage", None)
        usage = Usage(getattr(u, "input_tokens", 0) or 0, getattr(u, "output_tokens", 0) or 0)
        self._record(usage, label)
        log.info("生成完了 [%s] in=%d out=%d ≈$%.3f", label or "-",
                 usage.input_tokens, usage.output_tokens, usage.usd(self.model))
        return msg

    def _stream(self, params: dict[str, Any], fallbacks: bool):
        """サーバサイド fallback 付きで beta ストリーム。未対応 SDK では通常経路に落とす."""
        if fallbacks:
            try:
                with self.client.beta.messages.stream(
                    **params,
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                ) as stream:
                    return stream.get_final_message()
            except TypeError as e:
                log.debug("fallback 付き beta 経路が使えないため通常経路に切替: %s", e)
            except Exception as e:  # noqa: BLE001 - beta 未開放アカウントなど
                if "fallback" not in str(e).lower() and "beta" not in str(e).lower():
                    raise
                log.warning("fallback 未対応のため通常経路に切替: %s", e)
        with self.client.messages.stream(**params) as stream:
            return stream.get_final_message()


# ----------------------------------------------------------------------
# スタブ（API キー無しでパイプライン全体を動かすためのダミー生成器）
# ----------------------------------------------------------------------
def _stub_text(prompt: str) -> str:
    head = prompt.strip().splitlines()[0][:40] if prompt.strip() else "見出し"
    body = "これはスタブ出力です。UROKA_LLM_STUB=1 のため API を呼んでいません。\n\n"
    return f"{body}（依頼: {head}…）\n\n" + "本文サンプル。" * 60


def _stub_json(schema: dict[str, Any], prompt: str) -> dict[str, Any]:
    def build(node: dict[str, Any]) -> Any:
        t = node.get("type")
        if t == "object":
            return {k: build(v) for k, v in (node.get("properties") or {}).items()}
        if t == "array":
            item = build(node.get("items") or {"type": "string"})
            return [item, item]
        if t == "integer":
            return 1
        if t == "number":
            return 1.0
        if t == "boolean":
            return True
        return "スタブ"
    result = build(schema)
    return result if isinstance(result, dict) else {"value": result}
