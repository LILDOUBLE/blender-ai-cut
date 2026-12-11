"""AI B-roll & Image Matcher: scans local folder + Qwen4 semantic matching to timeline."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

from backend.ai_jumpcut import (
    DEFAULT_LLM_BASE_URL,
    DEFAULT_LLM_MODEL,
    _extract_json_object,
    transcribe_to_units,
)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


def scan_broll_folder(folder: str) -> List[Dict[str, str]]:
    root = Path(folder).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"素材文件夹不存在：{folder}")

    assets: List[Dict[str, str]] = []
    for p in sorted(root.iterdir()):
        if not p.is_file() or p.name.startswith("."):
            continue
        ext = p.suffix.lower()
        if ext in IMAGE_EXTS:
            assets.append({"id": str(len(assets) + 1), "type": "IMAGE", "name": p.name, "path": str(p)})
        elif ext in VIDEO_EXTS:
            assets.append({"id": str(len(assets) + 1), "type": "MOVIE", "name": p.name, "path": str(p)})
    return assets


def plan_broll_placements(
    audio_path: str,
    broll_dir: str,
    cues_json_path: str = "",
    max_items: int = 5,
    whisper_model: str = "auto",
    llm_base_url: str = DEFAULT_LLM_BASE_URL,
    llm_model: str = DEFAULT_LLM_MODEL,
    llm_api_key: str = "local",
    progress_cb=None,
) -> Dict[str, Any]:
    """Match local images/videos to timeline speech via Qwen4."""
    def _prog(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    assets = scan_broll_folder(broll_dir)
    if not assets:
        raise RuntimeError(f"素材文件夹中未找到可用图片或视频：{broll_dir}")

    transcript_lines: List[str] = []
    if cues_json_path and Path(cues_json_path).is_file():
        data = json.loads(Path(cues_json_path).read_text(encoding="utf-8"))
        for c in data.get("cues", []):
            transcript_lines.append(f"({c['start']:.2f}s - {c['end']:.2f}s): {c['text']}")
    else:
        _prog("1/2 Whisper 正在读取时间线语音...")
        units, _, _ = transcribe_to_units(audio_path, model_choice=whisper_model, min_pause_sec=0.35)
        for u in units:
            transcript_lines.append(f"({u.start:.2f}s - {u.end:.2f}s): {u.text}")

    if not transcript_lines:
        raise RuntimeError("未识别到语音内容，无法匹配 B-roll。")

    _prog(f"2/2 Qwen4 正在从 {len(assets)} 个素材中智能匹配 B-roll...")
    asset_lines = [f"[{a['id']}] ({a['type']}) {a['name']}" for a in assets]
    system_prompt = (
        "你是一位专业视频剪辑师。请根据带时间戳的口播文稿和本地素材列表（文件名通常描述了画面内容），\n"
        f"挑选最匹配的 1~{max_items} 个插入点，把对应素材作为 B-roll 插图/空镜叠在画面上。\n"
        "规则：\n"
        "1. 根据语义关联匹配文件名（若文件名较通用，可合理均匀分布到关键句处）。\n"
        "2. 每个 B-roll 持续 2.0 ~ 4.5 秒，且彼此时间不要重叠。\n"
        '3. 严格只输出 JSON：{"placements": [{"asset_id": 1, "start": 2.0, "duration": 3.0, "reason": "匹配理由"}]}'
    )
    user_prompt = (
        "口播时间轴：\n" + "\n".join(transcript_lines)
        + "\n\n本地素材列表：\n" + "\n".join(asset_lines)
        + "\n\n请输出 JSON："
    )

    endpoint = llm_base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": llm_model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {llm_api_key or 'local'}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        resp_data = json.loads(resp.read().decode("utf-8"))

    parsed = _extract_json_object(resp_data["choices"][0]["message"]["content"])
    asset_map = {a["id"]: a for a in assets}

    placements: List[Dict[str, Any]] = []
    for item in parsed.get("placements", [])[:max_items]:
        aid = str(item.get("asset_id", ""))
        if aid not in asset_map:
            continue
        a = asset_map[aid]
        start_s = max(0.0, float(item.get("start", 0.0)))
        dur_s = max(1.2, min(8.0, float(item.get("duration", 3.0))))
        placements.append(
            {
                "asset_id": aid,
                "type": a["type"],
                "name": a["name"],
                "path": a["path"],
                "start": round(start_s, 3),
                "duration": round(dur_s, 3),
                "reason": str(item.get("reason", "")),
            }
        )

    return {"placements": placements, "count": len(placements), "scanned_assets": len(assets)}
