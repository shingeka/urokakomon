"""YouTube Data API v3 — ショート動画のアップロード（OAuth 2.0 リフレッシュトークン方式）.

refresh_token の取り方は scripts/youtube_auth.py を参照。
dry_run=True の間は API を叩かない。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import requests

from ..util import env, get_logger

log = get_logger(__name__)

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPE = "https://www.googleapis.com/auth/youtube.upload"
CHUNK = 8 * 1024 * 1024


class YouTubeError(RuntimeError):
    pass


class YouTubeClient:
    def __init__(self, dry_run: bool = True, privacy: str = "public"):
        self.dry_run = dry_run
        self.privacy = privacy
        self.client_id = env("YOUTUBE_CLIENT_ID")
        self.client_secret = env("YOUTUBE_CLIENT_SECRET")
        self.refresh_token = env("YOUTUBE_REFRESH_TOKEN")

    @property
    def configured(self) -> bool:
        return all([self.client_id, self.client_secret, self.refresh_token])

    def access_token(self) -> str:
        r = requests.post(TOKEN_URL, data={
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "refresh_token": self.refresh_token,
            "grant_type": "refresh_token",
        }, timeout=30)
        if r.status_code >= 300:
            raise YouTubeError(f"アクセストークンの取得に失敗: {r.text[:300]}")
        return r.json()["access_token"]

    def upload(self, video_path: str | Path, title: str, description: str,
               tags: list[str] | None = None) -> str:
        path = Path(video_path)
        title = title[:100]                # YouTube のタイトル上限
        description = description[:4900]
        if self.dry_run:
            log.info("[dry-run] YouTube へアップロード予定: %s\n  title=%s\n  desc=%s",
                     path, title, description.replace("\n", " / ")[:160])
            return "dryrun-video-id"
        if not self.configured:
            raise YouTubeError(".env に YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / "
                               "YOUTUBE_REFRESH_TOKEN を設定してください")
        if not path.exists():
            raise YouTubeError(f"動画ファイルがありません: {path}")

        token = self.access_token()
        metadata: dict[str, Any] = {
            "snippet": {
                "title": title,
                "description": description,
                "tags": (tags or [])[:15],
                "categoryId": "27",       # Education
            },
            "status": {
                "privacyStatus": self.privacy,
                "selfDeclaredMadeForKids": False,
            },
        }
        size = path.stat().st_size
        r = requests.post(
            UPLOAD_URL,
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(size),
                "X-Upload-Content-Type": "video/mp4",
            },
            data=json.dumps(metadata).encode("utf-8"),
            timeout=60,
        )
        if r.status_code >= 300 or "location" not in {k.lower() for k in r.headers}:
            raise YouTubeError(f"アップロードセッションの作成に失敗: HTTP {r.status_code} {r.text[:300]}")
        session_url = r.headers.get("Location") or r.headers.get("location")

        with path.open("rb") as f:
            offset = 0
            while offset < size:
                chunk = f.read(CHUNK)
                end = offset + len(chunk) - 1
                resp = requests.put(
                    session_url,
                    headers={"Content-Length": str(len(chunk)),
                             "Content-Range": f"bytes {offset}-{end}/{size}"},
                    data=chunk, timeout=300)
                if resp.status_code in (200, 201):
                    video_id = resp.json().get("id", "")
                    log.info("アップロード完了: https://youtube.com/watch?v=%s", video_id)
                    return video_id
                if resp.status_code == 308:      # 継続
                    offset = end + 1
                    continue
                raise YouTubeError(f"アップロード中にエラー HTTP {resp.status_code}: {resp.text[:300]}")
        raise YouTubeError("アップロードが完了しませんでした")


def auth_url(client_id: str) -> str:
    """初回認可 URL（scripts/youtube_auth.py から使う）."""
    from urllib.parse import urlencode

    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": client_id,
        "redirect_uri": "http://localhost:8765/",
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
    })
