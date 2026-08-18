"""投稿スケジューラ — 日本時間の「見られる時間帯」に投稿枠を割り当てる."""
from __future__ import annotations

from datetime import datetime, timedelta

from ..util import JST, now_jst


def next_slots(hours: list[int], count: int, start: datetime | None = None,
               skip_first_day_past: bool = True) -> list[datetime]:
    """指定時刻（JST）の投稿枠を count 個、未来方向に生成する.

    例: hours=[7,12,21], count=5 → 今日21時, 明日7時, 明日12時, 明日21時, 明後日7時 …
    """
    if not hours:
        hours = [12]
    base = (start or now_jst()).astimezone(JST)
    slots: list[datetime] = []
    day = 0
    while len(slots) < count and day < 400:
        for h in sorted(hours):
            candidate = (base + timedelta(days=day)).replace(
                hour=h, minute=0, second=0, microsecond=0)
            if day == 0 and skip_first_day_past and candidate <= base:
                continue
            slots.append(candidate)
            if len(slots) >= count:
                break
        day += 1
    return slots


def spread_weekly(hours: list[int], per_week: int, weeks: int = 1,
                  start: datetime | None = None) -> list[datetime]:
    """週 per_week 本のペースで枠を作る（ショート動画向け）."""
    base = (start or now_jst()).astimezone(JST)
    total = max(1, per_week) * max(1, weeks)
    interval_days = max(1, 7 // max(1, per_week))
    hour = sorted(hours)[0] if hours else 19
    slots: list[datetime] = []
    day = 1
    while len(slots) < total:
        slots.append((base + timedelta(days=day)).replace(
            hour=hour, minute=0, second=0, microsecond=0))
        day += interval_days
    return slots
