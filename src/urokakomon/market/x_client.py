"""X (旧Twitter) API v2 クライアント — OAuth 1.0a User Context を自前署名で実装.

依存を増やさないため requests-oauthlib は使わない（署名は 30 行で済む）。
dry_run=True の間は 1 度も送信せず、送る予定の内容をログに出すだけ。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from urllib.parse import quote

import requests

from ..util import env, get_logger, jp_len

log = get_logger(__name__)

TWEETS_URL = "https://api.x.com/2/tweets"


class XError(RuntimeError):
    pass


def _pct(value: str) -> str:
    return quote(str(value), safe="~")


def _oauth_header(method: str, url: str, creds: dict[str, str]) -> str:
    params = {
        "oauth_consumer_key": creds["api_key"],
        "oauth_nonce": secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_token": creds["access_token"],
        "oauth_version": "1.0",
    }
    base = "&".join([
        method.upper(),
        _pct(url),
        _pct("&".join(f"{_pct(k)}={_pct(v)}" for k, v in sorted(params.items()))),
    ])
    key = f"{_pct(creds['api_secret'])}&{_pct(creds['access_token_secret'])}".encode()
    signature = base64.b64encode(hmac.new(key, base.encode(), hashlib.sha1).digest()).decode()
    params["oauth_signature"] = signature
    return "OAuth " + ", ".join(f'{_pct(k)}="{_pct(v)}"' for k, v in sorted(params.items()))


class XClient:
    def __init__(self, dry_run: bool = True, max_chars: int = 140):
        self.dry_run = dry_run
        self.max_chars = max_chars
        self.creds = {
            "api_key": env("X_API_KEY"),
            "api_secret": env("X_API_SECRET"),
            "access_token": env("X_ACCESS_TOKEN"),
            "access_token_secret": env("X_ACCESS_TOKEN_SECRET"),
        }

    @property
    def configured(self) -> bool:
        return all(self.creds.values())

    def post(self, text: str, in_reply_to: str | None = None) -> str:
        if jp_len(text) > self.max_chars:
            raise XError(f"文字数超過（{jp_len(text)} > {self.max_chars}）: {text[:40]}…")
        if self.dry_run:
            log.info("[dry-run] X へ投稿予定 (%d字)%s:\n%s", jp_len(text),
                     f" ↩︎{in_reply_to}" if in_reply_to else "", text)
            return f"dryrun-{secrets.token_hex(4)}"
        if not self.configured:
            raise XError(".env に X_API_KEY / X_API_SECRET / X_ACCESS_TOKEN / "
                         "X_ACCESS_TOKEN_SECRET を設定してください")

        payload: dict[str, Any] = {"text": text}
        if in_reply_to:
            payload["reply"] = {"in_reply_to_tweet_id": in_reply_to}
        headers = {
            "Authorization": _oauth_header("POST", TWEETS_URL, self.creds),
            "Content-Type": "application/json",
        }
        r = requests.post(TWEETS_URL, headers=headers, data=json.dumps(payload), timeout=30)
        if r.status_code == 429:
            raise XError(f"レート制限に達しました（X の無料枠は投稿数が非常に少ない）: {r.text[:200]}")
        if r.status_code >= 300:
            raise XError(f"投稿に失敗しました HTTP {r.status_code}: {r.text[:300]}")
        return str(r.json().get("data", {}).get("id", ""))

    def post_thread(self, texts: list[str]) -> list[str]:
        ids: list[str] = []
        parent: str | None = None
        for t in texts:
            tid = self.post(t, in_reply_to=parent)
            ids.append(tid)
            parent = tid
            if not self.dry_run:
                time.sleep(2)
        return ids
