"""AI-corrected semantic dynamic subtitles:
1. Whisper extracts word-level timestamps.
2. Local Qwen4-35B-A3B simultaneously fixes typos AND splits into complete, natural semantic sentences (never breaking words/numbers like '2026年' or '开源').
3. Sequence alignment maps Qwen4's clean sentences back onto exact Whisper word timestamps.
4. Remotion renders clean, customizable-font, cinema-grade alpha subtitles.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple

from backend.ai_jumpcut import (
    DEFAULT_LLM_BASE_URL,
    DEFAULT_LLM_MODEL,
    _extract_json_object,
    _extract_wav_16k,
    _load_wav_16k_float32,
    resolve_local_whisper_model,
)
from backend.media_ops import probe_media
from backend.remotion_ops import DEFAULT_REMOTION_DIR, ROOT_DIR

_PUNCT_END = re.compile(r"[。！？!?；;，,、]$")
_STRIP_PUNCT_RE = re.compile(r"[\s，。！？、；：,.!?;:\"'“”‘’（）()《》【】\[\]-]+")


def _fmt_srt_time(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _build_char_timeline(words: List[Dict[str, Any]]) -> Tuple[str, List[Tuple[float, float]]]:
    """Expand word timestamps into a per-character timeline (normalized without punctuation)."""
    chars: List[str] = []
    times: List[Tuple[float, float]] = []
    for w in words:
        clean = _STRIP_PUNCT_RE.sub("", w["text"]).lower()
        if not clean:
            continue
        w0, w1 = float(w["start"]), float(w["end"])
        step = max(0.01, (w1 - w0) / len(clean))
        for idx, ch in enumerate(clean):
            chars.append(ch)
            times.append((w0 + idx * step, w0 + (idx + 1) * step))
    return "".join(chars), times


def _tokenize_for_display(text: str) -> List[str]:
    """Split clean subtitle sentence into natural highlight tokens (keeps English/numbers intact)."""
    tokens = re.findall(r"[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*|[\u4e00-\u9fff]|[^\s]", text.strip())
    grouped: List[str] = []
    for tok in tokens:
        if grouped and re.match(r"^[，。！？、；：,.!?;:]$", tok):
            grouped[-1] += tok
        else:
            grouped.append(tok)
    return grouped


def _align_sentences_to_words(
    sentences: List[str],
    words: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Align Qwen4's clean semantic sentences back onto Whisper's exact word-level timeline."""
    ref_str, ref_times = _build_char_timeline(words)
    if not ref_str or not sentences:
        return []

    sent_clean = [_STRIP_PUNCT_RE.sub("", s).lower() for s in sentences]
    hyp_str = "".join(sent_clean)
    if not hyp_str:
        return []

    # Map each char index in hyp_str -> closest index in ref_str via SequenceMatcher
    sm = difflib.SequenceMatcher(None, hyp_str, ref_str, autojunk=False)
    hyp_to_ref: List[int] = [0] * len(hyp_str)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if i2 <= i1:
            continue
        span_h = i2 - i1
        span_r = max(1, j2 - j1)
        for k in range(span_h):
            mapped = j1 + int(round((k / max(1, span_h - 1)) * (span_r - 1))) if span_h > 1 else j1
            hyp_to_ref[i1 + k] = max(0, min(len(ref_times) - 1, mapped))

    cues: List[Dict[str, Any]] = []
    cursor = 0
    for s_raw, s_norm in zip(sentences, sent_clean):
        s_text = s_raw.strip()
        if not s_text:
            continue
        n_chars = len(s_norm)
        if n_chars == 0:
            continue

        start_idx = hyp_to_ref[min(cursor, len(hyp_to_ref) - 1)]
        end_idx = hyp_to_ref[min(cursor + n_chars - 1, len(hyp_to_ref) - 1)]
        if end_idx < start_idx:
            end_idx = start_idx

        c_start = ref_times[start_idx][0]
        c_end = ref_times[end_idx][1]
        if cues and c_start < cues[-1]["end"]:
            c_start = cues[-1]["end"]
        if c_end <= c_start + 0.08:
            c_end = c_start + 0.15

        # Distribute word highlight timings proportionally across display tokens
        tokens = _tokenize_for_display(s_text)
        weights = [max(1, len(_STRIP_PUNCT_RE.sub("", t))) for t in tokens]
        total_w = sum(weights) or 1
        dur = max(0.08, c_end - c_start)
        t_cur = c_start
        cue_words: List[Dict[str, Any]] = []
        for tok, wt in zip(tokens, weights):
            seg_d = dur * (wt / total_w)
            cue_words.append(
                {"text": tok, "start": round(t_cur, 3), "end": round(t_cur + seg_d, 3)}
            )
            t_cur += seg_d
        if cue_words:
            cue_words[-1]["end"] = round(c_end, 3)

        cues.append(
            {
                "id": len(cues) + 1,
                "start": round(c_start, 3),
                "end": round(c_end, 3),
                "text": s_text,
                "words": cue_words,
            }
        )
        cursor += n_chars

    return cues


def _fallback_group_words(words: List[Dict[str, Any]], max_chars: int = 16) -> List[Dict[str, Any]]:
    """Fallback sentence grouping when LLM is disabled or unreachable."""
    if not words:
        return []
    cues: List[Dict[str, Any]] = []
    buf: List[Dict[str, Any]] = [words[0]]

    def _flush():
        parts: List[str] = []
        for w in buf:
            t = w["text"]
            if parts and parts[-1][-1].isascii() and t[0].isascii():
                parts.append(" " + t)
            else:
                parts.append(t)
        cues.append(
            {
                "id": len(cues) + 1,
                "start": round(buf[0]["start"], 3),
                "end": round(buf[-1]["end"], 3),
                "text": "".join(parts).strip("，。！？,!? "),
                "words": list(buf),
            }
        )

    for w in words[1:]:
        prev = buf[-1]
        gap = w["start"] - prev["end"]
        cur_len = sum(len(x["text"]) for x in buf)
        if gap >= 0.45 or (cur_len >= 6 and bool(_PUNCT_END.search(prev["text"]))) or cur_len >= max_chars:
            _flush()
            buf = [w]
        else:
            buf.append(w)
    _flush()
    return cues


def semantic_split_and_fix_with_llm(
    words: List[Dict[str, Any]],
    max_chars: int = 16,
    base_url: str = DEFAULT_LLM_BASE_URL,
    model_name: str = DEFAULT_LLM_MODEL,
    api_key: str = "local",
    timeout_sec: int = 120,
) -> List[str]:
    """Ask local Qwen4 to fix typos AND split transcript into complete, natural subtitle lines."""
    raw_parts: List[str] = []
    for w in words:
        t = w["text"]
        if raw_parts and raw_parts[-1][-1].isascii() and t[0].isascii():
            raw_parts.append(" " + t)
        else:
            raw_parts.append(t)
    full_text = "".join(raw_parts).strip()

    system_prompt = (
        "你是一位顶级中文影视与知识区字幕师。请将下面这段语音识别文本：\n"
        "1. 修正同音错别字、AI/科技专有名词和多余空格（例如“生徒模型”→“生图模型”，“G TA 6”→“GTA 6”，“20 26年”→“2026年”）。\n"
        f"2. 严格按照**完整的中文语义短句/分句**切分成若干行字幕（每行尽量控制在 6~{max_chars} 个字）。\n"
        "3. **严禁**把完整词语、年份、专有名词或主谓结构硬生生劈成两行（绝不能出现上一行结尾是“20”、下一行开头是“26年”，或上一行结尾孤零零挂着“开源”这种情况！）。\n"
        "4. 不要删减或篡改原话内容，去掉每行末尾的逗号和句号（保留问号/感叹号）。\n"
        '5. 严格只输出合法 JSON：{"lines": ["第一句完整字幕", "第二句完整字幕", ...]}'
    )
    user_prompt = f"原始识别文本：\n{full_text}\n\n请输出 JSON："

    endpoint = base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": model_name,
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
            "Authorization": f"Bearer {api_key or 'local'}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        resp_data = json.loads(resp.read().decode("utf-8"))

    parsed = _extract_json_object(resp_data["choices"][0]["message"]["content"])
    lines = [str(x).strip() for x in parsed.get("lines", []) if str(x).strip()]
    if not lines:
        raise ValueError("LLM returned empty subtitle lines.")
    return lines


def generate_dynamic_subtitles(
    audio_path: str,
    fps: float = 30.0,
    width: int = 1920,
    height: int = 1080,
    duration_sec: float = 0.0,
    style: str = "clean_cinema",
    font_family: str = "Noto Sans CJK SC",
    accent_color: str = "#fbbf24",
    font_size: int = 52,
    max_chars: int = 16,
    codec: str = "vp9",
    whisper_model: str = "auto",
    use_llm_fix: bool = True,
    llm_base_url: str = DEFAULT_LLM_BASE_URL,
    llm_model: str = DEFAULT_LLM_MODEL,
    llm_api_key: str = "local",
    output_dir: str = "",
    progress_cb=None,
) -> Dict[str, Any]:
    """Full v2 subtitle pipeline: Whisper -> Qwen4 semantic sentence split & typo fix -> Remotion alpha render."""
    from faster_whisper import WhisperModel

    def _prog(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    info = probe_media(audio_path)
    total_dur = max(duration_sec, info.duration)

    _prog("1/3 Whisper 正在识别字级时间轴...")
    model_ref = resolve_local_whisper_model(whisper_model)
    model = WhisperModel(
        model_ref,
        device="cpu",
        compute_type="int8",
        local_files_only=Path(model_ref).exists(),
    )

    with tempfile.TemporaryDirectory(prefix="aivs_sub_") as tmp:
        wav_path = Path(tmp) / "mix_16k.wav"
        _extract_wav_16k(audio_path, wav_path)
        audio_arr = _load_wav_16k_float32(wav_path)

        segs, _ = model.transcribe(
            audio_arr,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 200, "speech_pad_ms": 50},
            beam_size=5,
        )
        words: List[Dict[str, Any]] = []
        for s in segs:
            if s.words:
                for w in s.words:
                    txt = (w.word or "").strip()
                    if txt and float(w.end) > float(w.start):
                        words.append(
                            {
                                "text": txt,
                                "start": round(float(w.start), 3),
                                "end": round(float(w.end), 3),
                            }
                        )

    if not words:
        raise RuntimeError("未识别到可用于生成字幕的人声内容。")

    llm_used = False
    cues: List[Dict[str, Any]] = []
    if use_llm_fix:
        _prog("2/3 Qwen4 正在按完整语义断句并纠错...")
        try:
            clean_lines = semantic_split_and_fix_with_llm(
                words=words,
                max_chars=max_chars,
                base_url=llm_base_url,
                model_name=llm_model,
                api_key=llm_api_key,
            )
            cues = _align_sentences_to_words(clean_lines, words)
            llm_used = len(cues) > 0
        except Exception:
            llm_used = False

    if not cues:
        cues = _fallback_group_words(words, max_chars=max_chars)

    out_root = (
        Path(output_dir).resolve()
        if output_dir
        else (ROOT_DIR / "_cache" / "subtitles").resolve()
    )
    out_root.mkdir(parents=True, exist_ok=True)
    sig = hashlib.sha1(f"{audio_path}|{time.time_ns()}".encode("utf-8")).hexdigest()[:8]

    srt_path = out_root / f"subtitles_{sig}.srt"
    srt_lines: List[str] = []
    for c in cues:
        srt_lines.append(str(c["id"]))
        srt_lines.append(f"{_fmt_srt_time(c['start'])} --> {_fmt_srt_time(c['end'])}")
        srt_lines.append(c["text"])
        srt_lines.append("")
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

    cues_path = out_root / f"cues_{sig}.json"
    cues_path.write_text(
        json.dumps({"duration": total_dur, "cues": cues}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    _prog("3/3 Remotion 正在渲染高颜值透明字幕...")
    props_path = out_root / f"props_{sig}.json"
    props_payload = {
        "cues": cues,
        "style": style,
        "fontFamily": font_family,
        "accentColor": accent_color,
        "fontSize": int(font_size),
        "bottomPadding": max(48, int(round(height * 0.08))),
        "durationSec": round(total_dur, 3),
        "fps": int(round(fps)),
        "width": int(width),
        "height": int(height),
    }
    props_path.write_text(json.dumps(props_payload, ensure_ascii=False), encoding="utf-8")

    ext = "mov" if codec == "prores" else "webm"
    out_video = out_root / f"DynamicSubtitles_{sig}.{ext}"
    remotion_bin = DEFAULT_REMOTION_DIR / "node_modules" / ".bin" / "remotion"
    cmd = [
        str(remotion_bin),
        "render",
        "src/index.ts",
        "DynamicSubtitles",
        str(out_video),
        f"--props={str(props_path)}",
        "--image-format=png",
        "--log=error",
    ]
    if codec == "prores":
        cmd += ["--codec=prores", "--prores-profile=4444", "--pixel-format=yuva444p10le"]
    else:
        cmd += ["--codec=vp9", "--pixel-format=yuva420p"]

    proc = subprocess.run(cmd, cwd=str(DEFAULT_REMOTION_DIR), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Remotion subtitle render failed: {(proc.stderr or proc.stdout).strip()}")

    return {
        "overlay_path": str(out_video),
        "srt_path": str(srt_path),
        "cues_path": str(cues_path),
        "cue_count": len(cues),
        "llm_used": llm_used,
        "style": style,
        "font_family": font_family,
        "duration": total_dur,
    }


def rerender_subtitles_from_cues(
    cues_json_path: str,
    fps: float = 30.0,
    width: int = 1920,
    height: int = 1080,
    style: str = "clean_cinema",
    font_family: str = "Noto Sans CJK SC",
    accent_color: str = "#fbbf24",
    font_size: int = 52,
    codec: str = "vp9",
    output_dir: str = "",
    progress_cb=None,
) -> Dict[str, Any]:
    """Fast re-render of Remotion subtitles directly from an edited cues JSON (skips Whisper/LLM)."""
    if progress_cb:
        progress_cb("正在根据修改稿重新渲染 Remotion 字幕...")

    src = Path(cues_json_path).resolve()
    payload = json.loads(src.read_text(encoding="utf-8"))
    cues = payload.get("cues", [])
    total_dur = float(payload.get("duration") or (cues[-1]["end"] + 0.5 if cues else 5.0))
    if not cues:
        raise RuntimeError("字幕稿为空，无法渲染。")

    # Recompute token highlight timings in case user edited the text
    for c in cues:
        tokens = _tokenize_for_display(c["text"])
        weights = [max(1, len(_STRIP_PUNCT_RE.sub("", t))) for t in tokens]
        total_w = sum(weights) or 1
        c_start, c_end = float(c["start"]), float(c["end"])
        dur = max(0.08, c_end - c_start)
        t_cur = c_start
        new_words = []
        for tok, wt in zip(tokens, weights):
            seg_d = dur * (wt / total_w)
            new_words.append({"text": tok, "start": round(t_cur, 3), "end": round(t_cur + seg_d, 3)})
            t_cur += seg_d
        if new_words:
            new_words[-1]["end"] = round(c_end, 3)
        c["words"] = new_words

    out_root = Path(output_dir).resolve() if output_dir else src.parent
    out_root.mkdir(parents=True, exist_ok=True)
    sig = hashlib.sha1(f"{src}|{time.time_ns()}".encode("utf-8")).hexdigest()[:8]

    # Save updated SRT
    srt_path = out_root / f"subtitles_edited_{sig}.srt"
    srt_lines: List[str] = []
    for idx, c in enumerate(cues, start=1):
        srt_lines.append(str(idx))
        srt_lines.append(f"{_fmt_srt_time(c['start'])} --> {_fmt_srt_time(c['end'])}")
        srt_lines.append(c["text"])
        srt_lines.append("")
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

    props_path = out_root / f"props_edited_{sig}.json"
    props_payload = {
        "cues": cues,
        "style": style,
        "fontFamily": font_family,
        "accentColor": accent_color,
        "fontSize": int(font_size),
        "bottomPadding": max(48, int(round(height * 0.08))),
        "durationSec": round(total_dur, 3),
        "fps": int(round(fps)),
        "width": int(width),
        "height": int(height),
    }
    props_path.write_text(json.dumps(props_payload, ensure_ascii=False), encoding="utf-8")

    ext = "mov" if codec == "prores" else "webm"
    out_video = out_root / f"DynamicSubtitles_edited_{sig}.{ext}"
    remotion_bin = DEFAULT_REMOTION_DIR / "node_modules" / ".bin" / "remotion"
    cmd = [
        str(remotion_bin),
        "render",
        "src/index.ts",
        "DynamicSubtitles",
        str(out_video),
        f"--props={str(props_path)}",
        "--image-format=png",
        "--log=error",
    ]
    if codec == "prores":
        cmd += ["--codec=prores", "--prores-profile=4444", "--pixel-format=yuva444p10le"]
    else:
        cmd += ["--codec=vp9", "--pixel-format=yuva420p"]

    proc = subprocess.run(cmd, cwd=str(DEFAULT_REMOTION_DIR), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Remotion subtitle re-render failed: {(proc.stderr or proc.stdout).strip()}")

    return {
        "overlay_path": str(out_video),
        "srt_path": str(srt_path),
        "cues_path": str(src),
        "cue_count": len(cues),
        "style": style,
        "font_family": font_family,
        "duration": total_dur,
    }
