"""YouTube ショート動画の自動生成.

台本(JSON) → 場面ごとの縦型 SVG → PNG → ffmpeg で 1080×1920 の mp4。
変換器や ffmpeg が無い環境では、素材と `render.sh` を書き出して手動書き出しに引き継ぐ。
音声は任意（edge-tts / espeak-ng / macOS say のいずれかがあれば自動でナレーションを付ける）。
"""
from __future__ import annotations

import shutil
import subprocess
from html import escape
from pathlib import Path
from typing import Any

from ..build.cover import svg_to_png
from ..util import ensure_dir, get_logger, jp_len

log = get_logger(__name__)

W, H = 1080, 1920
FONT_STACK = ("Noto Sans CJK JP,Noto Sans JP,Hiragino Sans,Yu Gothic,Meiryo,"
              "IPAexGothic,sans-serif")
THEME = {"bg1": "#0b1220", "bg2": "#152036", "accent": "#fbbf24", "text": "#ffffff",
         "sub": "#94a3b8"}


def wrap(text: str, max_units: int = 11) -> list[str]:
    lines: list[str] = []
    cur = ""
    for ch in text.replace("\n", ""):
        if jp_len(cur + ch) > max_units and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def scene_svg(caption: str, index: int, total: int, footer: str) -> str:
    lines = wrap(caption, 11)[:5]
    font_size = 108 if len(lines) <= 3 else 88
    line_h = int(font_size * 1.45)
    start_y = H // 2 - (line_h * len(lines)) // 2 + font_size // 2
    text_svg = "\n".join(
        f'  <text x="{W//2}" y="{start_y + i*line_h}" text-anchor="middle" font-size="{font_size}" '
        f'font-weight="bold" fill="{THEME["text"]}">{escape(line)}</text>'
        for i, line in enumerate(lines)
    )
    bar_w = int((W - 160) * (index / max(total, 1)))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}"
     font-family="{FONT_STACK}">
  <defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%" stop-color="{THEME['bg1']}"/><stop offset="100%" stop-color="{THEME['bg2']}"/>
  </linearGradient></defs>
  <rect width="{W}" height="{H}" fill="url(#g)"/>
  <rect x="80" y="{H-260}" width="{W-160}" height="8" fill="#ffffff" opacity="0.15"/>
  <rect x="80" y="{H-260}" width="{bar_w}" height="8" fill="{THEME['accent']}"/>
{text_svg}
  <text x="{W//2}" y="{H-170}" text-anchor="middle" font-size="40" fill="{THEME['sub']}">
    {escape(footer)}</text>
</svg>
"""


def _tts(text: str, out_wav: Path) -> bool:
    """使える TTS があればナレーション音声を作る."""
    if shutil.which("edge-tts"):
        cmd = ["edge-tts", "--voice", "ja-JP-NanamiNeural", "--text", text,
               "--write-media", str(out_wav)]
    elif shutil.which("say"):  # macOS
        cmd = ["say", "-v", "Kyoko", "-o", str(out_wav), "--data-format=LEF32@22050", text]
    elif shutil.which("espeak-ng"):
        cmd = ["espeak-ng", "-v", "ja", "-w", str(out_wav), text]
    else:
        return False
    return subprocess.run(cmd, capture_output=True).returncode == 0 and out_wav.exists()


def render_short(cfg, script: dict[str, Any], out_base: Path) -> Path | None:
    """台本から mp4 を生成する。作れなかった場合は None を返す."""
    scenes = script.get("scenes") or []
    if not scenes:
        return None
    work = ensure_dir(out_base)
    footer = f"{script.get('book_id', '')}".strip() or "Kindle"
    total_sec = 0.0
    frames: list[tuple[Path, float]] = []
    audio_parts: list[Path] = []

    for i, scene in enumerate(scenes, start=1):
        seconds = float(scene.get("seconds") or 4)
        seconds = max(1.5, min(seconds, 10.0))
        svg_path = work / f"scene_{i:02d}.svg"
        png_path = work / f"scene_{i:02d}.png"
        svg_path.write_text(scene_svg(scene.get("caption", ""), i, len(scenes), footer),
                            encoding="utf-8")
        if svg_to_png(svg_path, png_path, W, H):
            frames.append((png_path, seconds))
        narration = (scene.get("narration") or "").strip()
        if narration:
            wav = work / f"scene_{i:02d}.wav"
            if _tts(narration, wav):
                audio_parts.append(wav)
        total_sec += seconds

    if total_sec >= 60:
        log.warning("尺が %.1f 秒です。YouTube ショートは 60 秒未満に収めてください", total_sec)

    # 手動書き出し用の資料は常に残す
    (work / "storyboard.txt").write_text(_storyboard(script, total_sec), encoding="utf-8")
    concat = "\n".join(f"file '{p.name}'\nduration {d}" for p, d in frames)
    if frames:
        concat += f"\nfile '{frames[-1][0].name}'\n"   # concat demuxer の作法
    (work / "frames.txt").write_text(concat, encoding="utf-8")
    out_mp4 = out_base.with_suffix(".mp4")
    (work / "render.sh").write_text(_render_sh(out_mp4, bool(audio_parts)), encoding="utf-8")

    if not frames:
        log.warning("SVG→PNG 変換器が無いため動画化できません。%s の素材から手動で書き出してください", work)
        return None
    if not shutil.which("ffmpeg"):
        log.warning("ffmpeg が無いため動画化できません。素材は %s、手順は %s",
                    work, work / "render.sh")
        return None

    audio_path = None
    if audio_parts:
        audio_path = work / "narration.wav"
        listfile = work / "audio.txt"
        listfile.write_text("\n".join(f"file '{p.name}'" for p in audio_parts), encoding="utf-8")
        subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listfile.name,
                        "-c", "copy", audio_path.name], cwd=work, capture_output=True)

    cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "frames.txt"]
    if audio_path and audio_path.exists():
        cmd += ["-i", audio_path.name, "-c:a", "aac", "-shortest"]
    cmd += ["-vf", f"scale={W}:{H},format=yuv420p", "-r", "30", "-c:v", "libx264",
            "-preset", "medium", "-crf", "20", str(out_mp4.resolve())]
    result = subprocess.run(cmd, cwd=work, capture_output=True)
    if result.returncode != 0:
        log.warning("ffmpeg が失敗しました: %s", result.stderr.decode("utf-8", "ignore")[-500:])
        return None
    log.info("ショート動画を生成: %s（%.1f秒）", out_mp4, total_sec)
    return out_mp4


def _storyboard(script: dict[str, Any], total_sec: float) -> str:
    lines = [f"タイトル: {script.get('title', '')}",
             f"フック: {script.get('hook', '')}",
             f"想定尺: {total_sec:.1f} 秒", "", "--- 絵コンテ ---"]
    for i, s in enumerate(script.get("scenes", []), start=1):
        lines += [f"[{i}] {s.get('seconds', 0)}秒",
                  f"    画面: {s.get('caption', '')}",
                  f"    音声: {s.get('narration', '')}"]
    lines += ["", "--- 説明欄 ---", script.get("caption", "")]
    return "\n".join(lines)


def _render_sh(out_mp4: Path, has_audio: bool) -> str:
    audio = ' -i narration.wav -c:a aac -shortest' if has_audio else ""
    return f"""#!/usr/bin/env bash
# この場面素材から縦型ショート動画を書き出すコマンド。
# 必要なもの: ffmpeg（brew install ffmpeg / apt install ffmpeg）
set -euo pipefail
cd "$(dirname "$0")"
ffmpeg -y -f concat -safe 0 -i frames.txt{audio} \\
  -vf "scale={W}:{H},format=yuv420p" -r 30 -c:v libx264 -preset medium -crf 20 \\
  "{out_mp4.resolve()}"
echo "書き出しました: {out_mp4.resolve()}"
"""
