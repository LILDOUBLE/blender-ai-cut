"""Natural-language Blender VSE Timeline Agent powered by local Qwen4-35B-A3B.

Reads a JSON snapshot of the live VSE timeline and translates a user's Chinese/English instruction
into safe, undoable atomic timeline actions (and renders Remotion overlays on the fly if requested).
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict, List

from backend.ai_jumpcut import DEFAULT_LLM_BASE_URL, DEFAULT_LLM_MODEL, _extract_json_object
from backend.remotion_ops import VALID_COMPOSITIONS, render_overlay


def plan_agent_actions(
    instruction: str,
    timeline_snapshot: Dict[str, Any],
    llm_base_url: str = DEFAULT_LLM_BASE_URL,
    llm_model: str = DEFAULT_LLM_MODEL,
    llm_api_key: str = "local",
    overlay_codec: str = "vp9",
    progress_cb=None,
) -> Dict[str, Any]:
    """Translate a natural-language editing command into atomic Blender VSE actions."""
    def _prog(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    _prog("1/2 Qwen4 正在理解指令与时间线...")
    system_prompt = (
        "你是一位精通 Blender 视频序列编辑器（VSE）的 AI 剪辑助手。\n"
        "你会收到当前时间线的 JSON 状态（fps、分辨率、当前播放头秒数 playhead_sec、选中片段 active_strip、所有片段 strips）和用户的一句自然语言指令。\n"
        "请把用户意图拆解为一组安全、精确的原子操作 JSON，支持的操作类型（op）仅限以下 8 种：\n"
        '1. {"op": "trim_strip", "target": "片段名或ACTIVE", "trim_start_sec": 0.0, "trim_end_sec": 0.0}  # 正数表示裁掉开头/结尾多少秒\n'
        '2. {"op": "delete_strip", "target": "片段名或ACTIVE"}\n'
        '3. {"op": "move_strip", "target": "片段名或ACTIVE", "start_sec": 5.0, "channel": 0}  # channel=0表示不换轨\n'
        '4. {"op": "set_volume", "target": "片段名或ACTIVE或ALL_SOUND", "volume": 1.2}  # 相对倍率或绝对音量(0.0~2.0)\n'
        '5. {"op": "add_fade", "target": "片段名或ACTIVE", "fade_in_sec": 0.0, "fade_out_sec": 1.0}\n'
        '6. {"op": "add_zoom", "start_sec": 3.0, "end_sec": 6.0, "scale": 1.15}\n'
        '7. {"op": "add_overlay", "start_sec": 5.0, "duration_sec": 3.0, "composition": "TitleCard|LowerThird|PopCaption", "title": "标题", "subtitle": "", "accent_color": "#fbbf24"}\n'
        '8. {"op": "fit_canvas", "target": "片段名或ACTIVE或ALL_VISUAL", "mode": "COVER|FIT"}\n'
        "\n规则：\n"
        "- 如果用户说“当前/这里/播放头”，使用 playhead_sec；如果说“选中的/这个”，target 填 \"ACTIVE\"。\n"
        "- 如果用户说“最后2秒/结尾”，结合时间线总时长或目标片段时长准确计算。\n"
        "- 严格只输出合法 JSON：{\"summary\": \"一句话中文总结将要做什么\", \"actions\": [...]}"
    )

    user_prompt = (
        f"当前时间线状态：\n{json.dumps(timeline_snapshot, ensure_ascii=False)}\n\n"
        f"用户指令：{instruction}\n\n请输出 JSON："
    )

    endpoint = llm_base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": llm_model,
        "temperature": 0.1,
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
    actions: List[Dict[str, Any]] = parsed.get("actions", [])
    summary = str(parsed.get("summary", "已解析剪辑指令")).strip()

    fps = float(timeline_snapshot.get("fps") or 30.0)
    width = int(timeline_snapshot.get("width") or 1920)
    height = int(timeline_snapshot.get("height") or 1080)

    # Pre-render any requested Remotion overlays right here in the background worker
    for idx, act in enumerate(actions):
        if act.get("op") == "add_overlay":
            comp = str(act.get("composition", "TitleCard"))
            if comp not in VALID_COMPOSITIONS:
                comp = "TitleCard"
            title = str(act.get("title", "核心观点")).strip() or "核心观点"
            subtitle = str(act.get("subtitle", "")).strip()
            color = str(act.get("accent_color", "#fbbf24")).strip()
            if not color.startswith("#") or len(color) != 7:
                color = "#fbbf24"
            dur = max(1.0, min(10.0, float(act.get("duration_sec", 3.0))))
            _prog(f"2/2 Remotion 正在渲染卡片 ({title[:8]})...")
            res = render_overlay(
                composition=comp,
                title=title,
                subtitle=subtitle,
                accent_color=color,
                duration_sec=dur,
                fps=fps,
                width=width,
                height=height,
                codec=overlay_codec,
            )
            act["composition"] = comp
            act["overlay_path"] = res["overlay_path"]

    return {"summary": summary, "actions": actions, "action_count": len(actions)}
