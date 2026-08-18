"""投稿の実行 — キューに溜まった販促を X / YouTube へ送り出す."""
from __future__ import annotations

import json
from typing import Any

from ..store import Store
from ..util import get_logger, iso, now_jst
from .x_client import XClient, XError
from .youtube_client import YouTubeClient, YouTubeError

log = get_logger(__name__)


def post_due(cfg, store: Store, channel: str | None = None, limit: int = 20,
             approved: bool = False) -> dict[str, int]:
    """予約時刻を過ぎた投稿を送る.

    dry_run=True なら送信せずログのみ。
    human_review_required=True のときは approved=True（`--yes`）が無いと送らない。
    """
    dry = cfg.dry_run
    needs_review = bool(cfg.get("automation.human_review_required", True))
    if needs_review and not approved and not dry:
        log.warning("human_review_required=true です。実際に投稿するには `--yes` を付けてください。"
                    "以下は送信予定の一覧です（今回は送信しません）。")
        dry = True

    xc = XClient(dry_run=dry, max_chars=int(cfg.get("marketing.x.max_chars", 140)))
    yt = YouTubeClient(dry_run=dry, privacy=cfg.get("marketing.youtube.privacy", "public"))

    stats = {"posted": 0, "failed": 0, "skipped": 0}
    for row in store.due_posts(iso(now_jst()), channel=channel, limit=limit):
        try:
            if row["channel"] == "x":
                if not cfg.get("marketing.x.enabled", True):
                    stats["skipped"] += 1
                    continue
                if row["kind"] == "thread":
                    parts = [p.strip() for p in row["body"].split("\n---\n") if p.strip()]
                    ids = xc.post_thread(parts)
                    external = ids[0] if ids else ""
                else:
                    external = xc.post(row["body"])
            elif row["channel"] == "youtube":
                if not cfg.get("marketing.youtube.enabled", True):
                    stats["skipped"] += 1
                    continue
                payload: dict[str, Any] = json.loads(row["body"])
                if not row["media_path"] and not dry:
                    raise YouTubeError("動画ファイルが未生成です（ffmpeg が必要）")
                external = yt.upload(row["media_path"], payload.get("title", ""),
                                     payload.get("description", ""))
            else:
                stats["skipped"] += 1
                continue
        except (XError, YouTubeError, ValueError) as e:
            store.update_post(row["id"], status="failed", error=str(e)[:500])
            log.error("投稿に失敗 (id=%s): %s", row["id"], e)
            stats["failed"] += 1
            continue

        if dry:
            stats["skipped"] += 1   # dry-run ではキューを消費しない
            continue
        store.update_post(row["id"], status="posted", external_id=external,
                          posted_at=iso(now_jst()))
        stats["posted"] += 1

    log.info("投稿処理: 送信 %d / 失敗 %d / 保留 %d%s",
             stats["posted"], stats["failed"], stats["skipped"], "（dry-run）" if dry else "")
    return stats
