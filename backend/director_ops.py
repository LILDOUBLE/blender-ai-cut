"""AI Visual Director (B): Local Qwen4 plans zoom-in keyframes and auto Remotion overlays."""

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
from backend.remotion_ops import VALID_COMPOSITIONS, render_overlay


def plan_and_render_director(
    audio_path: str,
    fps: float = 30.0,
    width: int = 1920,
    height: int = 1080,
    codec: str = "vp9",
    whisper_model: str = "auto",
    llm_base_url: str = DEFAULT_LLM_BASE_URL,
    llm_model: str = DEFAULT_LLM_MODEL,
    llm_api_key: str = "local",
    max_overlays: int = 3,
    output_dir: str = "",
    progress_cb=None,
) -> Dict[str, Any]:
    """Transcribe timeline audio -> Qwen4 plans zooms & overlays -> render Remotion overlays."""
    def _prog(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    _prog("1/3 Whisper 正在读取时间线内容...")
    units, _, _ = transcribe_to_units(
        input_path=audio_path,
        model_choice=whisper_model,
        min_pause_sec=0.35,
    )
    if not units:
        raise RuntimeError("未识别到有效语音，无法规划重点缩放与动效。")

    transcript = "\n".join(
        f"[{u.id}] ({u.start:.2f}s - {u.end:.2f}s): {u.text}" for u in units
    )

    _prog("2/3 Qwen4 导演正在规划重点缩放与动效卡...")
    system_prompt = (
        "你是一位顶级短视频视觉导演。根据带时间戳的口播稿，为视频规划：\n"
        "1. zooms（镜头缓慢推拉放大）：挑 1~3 处核心观点或情绪强调句，在对应时间段缓慢放大画面（scale 建议 1.10~1.16）。\n"
        "2. overlays（Remotion 透明动效卡片）：挑 1~"
        f"{max_overlays} 处最需要视觉强化的节点，选择合适模板：\n"
        '   - "TitleCard"：核心观点大标题卡（适合大结论/开场钩子）\n'
        '   - "LowerThird"：左下角注解条（适合提到人物、产品、技术名词时）\n'
        '   - "PopCaption"：底部金句大花字（适合反问、反转、爆点金句）\n'
        "注意：标题要简短有力（不超过 14 个字），自动修正语音识别的同音错别字。\n"
        "严格输出 JSON：\n"
        '{"zooms": [{"start": 2.0, "end": 4.5, "scale": 1.12, "reason": "强调观点"}], '
        '"overlays": [{"start": 4.6, "duration": 2.6, "composition": "LowerThird", "title": "标题", "subtitle": "副标题", "accent_color": "#38bdf8"}]}'
    )
    user_prompt = f"以下是时间线逐字稿：\n{transcript}\n\n请输出视觉导演 JSON："

    endpoint = llm_base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": llm_model,
        "temperature": 0.25,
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

    zooms: List[Dict[str, Any]] = []
    for z in parsed.get("zooms", [])[:4]:
        try:
            s0 = float(z["start"])
            s1 = float(z["end"])
            sc = max(1.04, min(1.25, float(z.get("scale", 1.12))))
            if s1 > s0 + 0.4:
                zooms.append({"start": s0, "end": s1, "scale": sc, "reason": str(z.get("reason", ""))})
        except Exception:
            continue

    raw_overlays = parsed.get("overlays", [])[:max_overlays]
    rendered_overlays: List[Dict[str, Any]] = []
    for idx, ov in enumerate(raw_overlays, start=1):
        comp = str(ov.get("composition", "TitleCard"))
        if comp not in VALID_COMPOSITIONS:
            comp = "TitleCard"
        title = str(ov.get("title", "")).strip()
        if not title:
            continue
        subtitle = str(ov.get("subtitle", "")).strip()
        color = str(ov.get("accent_color", "#38bdf8")).strip()
        if not color.startswith("#") or len(color) != 7:
            color = "#38bdf8"
        start_s = max(0.0, float(ov.get("start", 0.0)))
        dur_s = max(1.2, min(6.0, float(ov.get("duration", 2.5))))

        _prog(f"3/3 Remotion 正在渲染动效 ({idx}/{len(raw_overlays)}: {title[:8]})...")
        res = render_overlay(
            composition=comp,
            title=title,
            subtitle=subtitle,
            accent_color=color,
            duration_sec=dur_s,
            fps=fps,
            width=width,
            height=height,
            output_dir=output_dir,
            codec=codec,
        )
        rendered_overlays.append(
            {
                "start": start_s,
                "duration": dur_s,
                "composition": comp,
                "title": title,
                "overlay_path": res["overlay_path"],
            }
        )

    return {
        "zooms": zooms,
        "overlays": rendered_overlays,
        "zoom_count": len(zooms),
        "overlay_count": len(rendered_overlays),
    }
