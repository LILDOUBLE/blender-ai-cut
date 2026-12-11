"""Local TTS dubbing client (connects to local Qwen3-TTS OpenAI-compatible server on :8189).

Zero torch/ROCm dependency inside ai-video-studio/.venv to avoid ctranslate2 double-free conflicts.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict

from backend.media_ops import normalize_audio_track, probe_media
from backend.remotion_ops import ROOT_DIR

DEFAULT_TTS_BASE_URL = "http://127.0.0.1:8189/v1"
DEFAULT_TTS_VOICE = "dylan"
START_SCRIPT = Path.home() / "start-occ-audio.sh"


def _is_tts_reachable(base_url: str, timeout: float = 2.0) -> bool:
    health_url = base_url.rstrip("/").replace("/v1", "") + "/health"
    for url in (health_url, base_url.rstrip("/") + "/models"):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            continue
    return False


def _ensure_local_tts_server(base_url: str, progress_cb=None) -> None:
    if _is_tts_reachable(base_url):
        return
    if "127.0.0.1:8189" in base_url and START_SCRIPT.exists():
        if progress_cb:
            progress_cb("正在启动本地 Qwen3-TTS 服务 (:8189)...")
        subprocess.run(["bash", str(START_SCRIPT)], capture_output=True, text=True, timeout=20)
        for _ in range(15):
            if _is_tts_reachable(base_url, timeout=1.5):
                return
            time.sleep(1.0)


def synthesize_local_dub(
    text: str,
    voice: str = DEFAULT_TTS_VOICE,
    base_url: str = DEFAULT_TTS_BASE_URL,
    api_key: str = "local",
    output_dir: str = "",
    normalize: bool = True,
    progress_cb=None,
) -> Dict:
    """Generate a short local TTS dubbing clip and loudness-normalize it to -16 LUFS 48kHz WAV."""
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("请输入要补录配音的台词内容。")

    _ensure_local_tts_server(base_url, progress_cb=progress_cb)

    if progress_cb:
        progress_cb(f"Qwen3-TTS ({voice}) 正在合成配音...")

    out_root = (
        Path(output_dir).resolve()
        if output_dir
        else (ROOT_DIR / "_cache" / "tts_dubs").resolve()
    )
    out_root.mkdir(parents=True, exist_ok=True)
    sig = hashlib.sha1(f"{clean_text}|{voice}|{time.time_ns()}".encode("utf-8")).hexdigest()[:8]
    raw_wav = out_root / f"dub_{voice}_{sig}_raw.wav"

    endpoint = base_url.rstrip("/") + "/audio/speech"
    body = {
        "model": "qwen3-tts",
        "input": clean_text,
        "voice": voice or DEFAULT_TTS_VOICE,
        "response_format": "wav",
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key or 'local'}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=240) as resp:
            audio_bytes = resp.read()
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"无法连接本地 TTS 服务 ({endpoint})，请确认 ~/start-occ-audio.sh 已启动：{exc}"
        )

    if len(audio_bytes) < 256:
        raise RuntimeError("TTS 返回音频数据异常为空。")

    raw_wav.write_bytes(audio_bytes)

    if normalize:
        if progress_cb:
            progress_cb("正在统一配音响度 (-16 LUFS)...")
        info = normalize_audio_track(str(raw_wav), str(out_root), target_i=-16.0)
        final_path = info.path
        duration = info.duration
    else:
        info = probe_media(str(raw_wav))
        final_path = info.path
        duration = info.duration

    return {
        "audio_path": final_path,
        "duration": duration,
        "voice": voice,
        "text": clean_text,
    }
