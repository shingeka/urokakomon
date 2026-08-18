#!/usr/bin/env python3
"""YouTube の refresh_token を取得する（初回だけ手元で 1 回実行する）.

前提: Google Cloud Console で YouTube Data API v3 を有効化し、
      OAuth クライアント（種類: デスクトップアプリ）を作成して
      .env に YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET を入れておく。

    python3 scripts/youtube_auth.py

ブラウザで許可 → 表示された refresh_token を .env の YOUTUBE_REFRESH_TOKEN に貼る。
"""
from __future__ import annotations

import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from urokakomon.market.youtube_client import TOKEN_URL, auth_url  # noqa: E402
from urokakomon.util import env, load_dotenv  # noqa: E402

PORT = 8765
_code: dict[str, str] = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        params = parse_qs(urlparse(self.path).query)
        _code["code"] = params.get("code", [""])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        body = "認可が完了しました。ターミナルに戻ってください。" if _code["code"] else "認可に失敗しました。"
        self.wfile.write(f"<html><body><h2>{body}</h2></body></html>".encode("utf-8"))

    def log_message(self, *args):  # ログを黙らせる
        pass


def main() -> int:
    load_dotenv()
    client_id, client_secret = env("YOUTUBE_CLIENT_ID"), env("YOUTUBE_CLIENT_SECRET")
    if not client_id or not client_secret:
        print("先に .env の YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET を設定してください")
        return 1

    url = auth_url(client_id)
    print(f"ブラウザで次の URL を開いて許可してください:\n{url}\n")
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001
        pass

    print(f"http://localhost:{PORT}/ で待機中…")
    server = HTTPServer(("localhost", PORT), Handler)
    server.handle_request()
    if not _code.get("code"):
        print("認可コードを取得できませんでした")
        return 1

    r = requests.post(TOKEN_URL, data={
        "code": _code["code"],
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": f"http://localhost:{PORT}/",
        "grant_type": "authorization_code",
    }, timeout=30)
    if r.status_code >= 300:
        print(f"トークン取得に失敗: {r.text[:300]}")
        return 1
    token = r.json().get("refresh_token", "")
    if not token:
        print("refresh_token が返りませんでした。Google アカウントのアプリ連携を解除してから再実行してください。")
        return 1
    print("\n=== .env に次の行を貼ってください ===")
    print(f"YOUTUBE_REFRESH_TOKEN={token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
