"""Remotion transparent overlay renderer for AI Video Studio."""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path
from typing import Dict

from backend.media_ops import probe_media

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_REMOTION_DIR = ROOT_DIR / "remotion_overlays"

VALID_COMPOSITIONS = ("TitleCard", "LowerThird", "PopCaption")


def render_overlay(
    composition: str,
    title: str,
    subtitle: str = "",
    accent_color: str = "#38bdf8",
    duration_sec: float = 3.0,
    fps: float = 30.0,
    width: int = 1920,
    height: int = 1080,
    output_dir: str = "",
    codec: str = "vp9",
    remotion_dir: str = "",
) -> Dict:
    """Render a transparent overlay video via local Remotion CLI."""
    if composition not in VALID_COMPOSITIONS:
        raise ValueError(
            f"Unsupported composition '{composition}'. Choose from {VALID_COMPOSITIONS}."
        )

    proj_dir = Path(remotion_dir).resolve() if remotion_dir else DEFAULT_REMOTION_DIR
    remotion_bin = proj_dir / "node_modules" / ".bin" / "remotion"
    if not remotion_bin.exists():
        raise FileNotFoundError(
            f"Remotion CLI not found at {remotion_bin}. Run npm install in {proj_dir}."
        )

    out_root = (
        Path(output_dir).resolve()
        if output_dir
        else (ROOT_DIR / "_cache" / "overlays").resolve()
    )
    out_root.mkdir(parents=True, exist_ok=True)

    ext = "mov" if codec == "prores" else "webm"
    sig = hashlib.sha1(
        f"{composition}|{title}|{subtitle}|{accent_color}|{duration_sec}|{fps}|{width}x{height}|{time.time_ns()}".encode(
            "utf-8"
        )
    ).hexdigest()[:10]
    out_path = out_root / f"{composition}_{sig}.{ext}"

    props = {
        "title": title,
        "subtitle": subtitle,
        "accentColor": accent_color,
        "durationSec": duration_sec,
        "fps": int(round(fps)),
        "width": int(width),
        "height": int(height),
    }

    cmd = [
        str(remotion_bin),
        "render",
        "src/index.ts",
        composition,
        str(out_path),
        f"--props={json.dumps(props, ensure_ascii=False)}",
        "--image-format=png",
        "--log=error",
    ]

    if codec == "prores":
        cmd += [
            "--codec=prores",
            "--prores-profile=4444",
            "--pixel-format=yuva444p10le",
        ]
    else:
        cmd += [
            "--codec=vp9",
            "--pixel-format=yuva420p",
        ]

    proc = subprocess.run(
        cmd,
        cwd=str(proj_dir),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Remotion render failed (code {proc.returncode}): {err}")

    info = probe_media(str(out_path))
    return {
        "composition": composition,
        "title": title,
        "subtitle": subtitle,
        "accent_color": accent_color,
        "overlay_path": info.path,
        "duration": info.duration,
        "fps": info.fps,
        "width": info.width,
        "height": info.height,
        "codec": codec,
    }
