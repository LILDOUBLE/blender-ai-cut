"""AI Semantic Jumpcut v2:
- Local faster-whisper-large-v3-turbo (word-level timestamps + Silero VAD)
- 10ms RMS acoustic boundary snapping (prevents clipped consonants & trailing breaths)
- Fine-grained phrase/filler splitting for surgical mid-sentence cleanup
- Local Qwen4-35B-A3B semantic review (removes NG/retakes/fillers + marks topic breaks for natural breathing)
- 3 built-in pacing presets: tight (short-form), balanced (talking-head), relaxed (podcast)
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.media_ops import SpeechSegment, build_plan_dict, probe_media

DEFAULT_LLM_BASE_URL = "http://127.0.0.1:8080/v1"
DEFAULT_LLM_MODEL = "qwen4-35b-a3b-ud-q4_k_xl"

PACING_PRESETS: Dict[str, Dict[str, float]] = {
    "tight": {
        "min_pause": 0.20,
        "padding": 0.04,
        "merge_gap": 0.08,
        "topic_extra_tail": 0.14,
    },
    "balanced": {
        "min_pause": 0.30,
        "padding": 0.07,
        "merge_gap": 0.14,
        "topic_extra_tail": 0.22,
    },
    "relaxed": {
        "min_pause": 0.48,
        "padding": 0.11,
        "merge_gap": 0.25,
        "topic_extra_tail": 0.30,
    },
}


@dataclass
class UtteranceUnit:
    id: int
    start: float
    end: float
    text: str


def resolve_local_whisper_model(preferred: str = "auto") -> str:
    """Prefer already-cached HuggingFace faster-whisper snapshots to avoid re-downloading."""
    if preferred and preferred != "auto" and Path(preferred).exists():
        return preferred

    hf_hub = Path.home() / ".cache" / "huggingface" / "hub"
    candidates = [
        "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo",
        "models--Systran--faster-whisper-small",
    ]
    if preferred == "small":
        candidates.reverse()

    for repo_dir in candidates:
        snap_root = hf_hub / repo_dir / "snapshots"
        if snap_root.is_dir():
            snaps = sorted(
                [p for p in snap_root.iterdir() if p.is_dir() and (p / "model.bin").exists()],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if snaps:
                return str(snaps[0])

    return "mobiuslabsgmbh/faster-whisper-large-v3-turbo" if preferred == "auto" else preferred


def _extract_wav_16k(input_path: str, out_wav: Path) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        input_path,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def _load_wav_16k_float32(wav_path: Path):
    """Read 16kHz mono PCM16 WAV into float32 numpy array (bypasses PyAV version issues)."""
    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.readframes(wf.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def _compute_rms_envelope(audio, sr: int = 16000, frame_ms: int = 10):
    """Compute 10ms RMS energy envelope and adaptive speech threshold."""
    import numpy as np

    hop = max(1, int(sr * frame_ms / 1000))
    n_frames = len(audio) // hop
    if n_frames <= 0:
        return np.zeros(1, dtype=np.float32), 0.01, frame_ms / 1000.0

    trimmed = audio[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1) + 1e-12)

    noise_floor = float(np.percentile(rms, 15))
    speech_ref = float(np.percentile(rms, 85))
    # Adaptive threshold slightly above noise floor, capped relative to speech level
    thresh = max(noise_floor * 2.2, speech_ref * 0.12, 0.004)
    return rms, thresh, frame_ms / 1000.0


def _snap_boundaries_with_rms(
    segments: List[SpeechSegment],
    rms,
    thresh: float,
    frame_sec: float,
    duration: float,
    padding_sec: float,
) -> List[SpeechSegment]:
    """Refine each segment's start/end against 10ms acoustic RMS energy.

    - Prevents clipped initial consonants by expanding outward if speech energy starts earlier.
    - Prevents trailing breaths/dead air by pulling inward if Whisper over-extended into silence.
    """
    n = len(rms)
    if n <= 2 or not segments:
        return segments

    search_frames = max(2, int(round(0.14 / frame_sec)))
    pad_frames = max(0, int(round(padding_sec / frame_sec)))
    snapped: List[SpeechSegment] = []

    for seg in segments:
        i_start = max(0, min(n - 1, int(round(seg.start / frame_sec))))
        i_end = max(i_start + 1, min(n - 1, int(round(seg.end / frame_sec))))

        # Refine start: if currently in speech, walk slightly left to true onset; if in silence, walk right to onset
        if rms[i_start] >= thresh:
            lo = max(0, i_start - search_frames)
            cur = i_start
            while cur > lo and rms[cur - 1] >= thresh * 0.75:
                cur -= 1
            new_start = max(0, cur - pad_frames)
        else:
            hi = min(i_end, i_start + search_frames)
            cur = i_start
            while cur < hi and rms[cur] < thresh:
                cur += 1
            new_start = max(0, cur - pad_frames)

        # Refine end: if currently in speech, walk slightly right to natural decay; if in silence, walk left
        if rms[i_end] >= thresh:
            hi = min(n - 1, i_end + search_frames)
            cur = i_end
            while cur < hi and rms[cur + 1] >= thresh * 0.65:
                cur += 1
            new_end = min(n - 1, cur + pad_frames)
        else:
            lo = max(new_start + 1, i_end - search_frames)
            cur = i_end
            while cur > lo and rms[cur] < thresh * 0.85:
                cur -= 1
            new_end = min(n - 1, cur + pad_frames)

        s0 = max(0.0, new_start * frame_sec)
        s1 = min(duration, (new_end + 1) * frame_sec)
        if s1 > s0 + 0.04:
            snapped.append(SpeechSegment(round(s0, 4), round(s1, 4)))

    return snapped


def _split_internal_silences_with_rms(
    segments: List[SpeechSegment],
    rms,
    thresh: float,
    frame_sec: float,
    min_pause_sec: float,
    padding_sec: float,
    duration: float,
) -> List[SpeechSegment]:
    """Split any segment that still contains an internal true acoustic pause >= min_pause_sec."""
    n = len(rms)
    if n <= 2 or not segments:
        return segments

    min_gap_frames = max(4, int(round(min_pause_sec / frame_sec)))
    pad_frames = max(0, int(round(padding_sec / frame_sec)))
    result: List[SpeechSegment] = []

    for seg in segments:
        i0 = max(0, min(n - 1, int(round(seg.start / frame_sec))))
        i1 = max(i0 + 1, min(n, int(round(seg.end / frame_sec))))

        # Find contiguous silent runs inside [i0, i1)
        silences: List[Tuple[int, int]] = []
        run_start: Optional[int] = None
        for idx in range(i0, i1):
            if rms[idx] < thresh:
                if run_start is None:
                    run_start = idx
            else:
                if run_start is not None:
                    if idx - run_start >= min_gap_frames:
                        silences.append((run_start, idx))
                    run_start = None
        if run_start is not None and (i1 - run_start) >= min_gap_frames:
            silences.append((run_start, i1))

        if not silences:
            result.append(seg)
            continue

        cur = i0
        for s_start, s_end in silences:
            # Keep speech before silence (+ padding)
            cut_end = min(i1, s_start + pad_frames)
            if cut_end > cur + 4:
                result.append(
                    SpeechSegment(
                        round(max(0.0, cur * frame_sec), 4),
                        round(min(duration, cut_end * frame_sec), 4),
                    )
                )
            cur = max(cur, s_end - pad_frames)
        if i1 > cur + 4:
            result.append(
                SpeechSegment(
                    round(max(0.0, cur * frame_sec), 4),
                    round(min(duration, i1 * frame_sec), 4),
                )
            )

    return result


def _fmt_srt_time(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(units: List[UtteranceUnit], srt_path: Path) -> None:
    lines: List[str] = []
    for idx, u in enumerate(units, start=1):
        lines.append(str(idx))
        lines.append(f"{_fmt_srt_time(u.start)} --> {_fmt_srt_time(u.end)}")
        lines.append(u.text.strip())
        lines.append("")
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text("\n".join(lines), encoding="utf-8")


_PUNCT_BREAK_RE = re.compile(r"[。！？!?；;，,、]$")
_FILLER_TOKENS = {"嗯", "啊", "呃", "额", "哦", "哎", "那个", "就是", "然后"}


def transcribe_to_units(
    input_path: str,
    model_choice: str = "auto",
    language: Optional[str] = None,
    min_pause_sec: float = 0.28,
    srt_out_path: Optional[Path] = None,
):
    """Run local faster-whisper with Silero VAD and word timestamps, returning (units, model_ref, audio_array)."""
    from faster_whisper import WhisperModel

    model_ref = resolve_local_whisper_model(model_choice)
    local_only = Path(model_ref).exists()
    model = WhisperModel(
        model_ref,
        device="cpu",
        compute_type="int8",
        local_files_only=local_only,
    )

    with tempfile.TemporaryDirectory(prefix="aivs_asr_") as tmp:
        wav_path = Path(tmp) / "audio_16k.wav"
        _extract_wav_16k(input_path, wav_path)
        audio_array = _load_wav_16k_float32(wav_path)

        segments_iter, _info = model.transcribe(
            audio_array,
            language=language or None,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={
                "min_silence_duration_ms": int(max(120, round(min_pause_sec * 1000 * 0.65))),
                "speech_pad_ms": 60,
            },
            beam_size=5,
        )

        words: List[Tuple[float, float, str]] = []
        for seg in segments_iter:
            if seg.words:
                for w in seg.words:
                    txt = (w.word or "").strip()
                    if not txt:
                        continue
                    w_start = float(w.start)
                    w_end = float(w.end)
                    if w_end > w_start:
                        words.append((w_start, w_end, txt))
            else:
                txt = (seg.text or "").strip()
                if txt and seg.end > seg.start:
                    words.append((float(seg.start), float(seg.end), txt))

    if not words:
        return [], model_ref, audio_array

    # Fine-grained splitting: pause >= min_pause, punctuation after >= 0.7s, or isolated filler tokens
    units: List[UtteranceUnit] = []
    cur_start, cur_end, cur_parts = words[0][0], words[0][1], [words[0][2]]

    for w_start, w_end, w_txt in words[1:]:
        gap = w_start - cur_end
        cur_dur = cur_end - cur_start
        prev_text = cur_parts[-1]
        cur_joined = "".join(cur_parts).strip("，。！？,!?、 ")
        w_clean = w_txt.strip("，。！？,!?、 ")

        should_split = (
            gap >= min_pause_sec
            or (cur_dur >= 0.7 and bool(_PUNCT_BREAK_RE.search(prev_text)))
            or (gap >= 0.14 and (cur_joined in _FILLER_TOKENS or w_clean in _FILLER_TOKENS))
            or cur_dur >= 5.0
        )
        if should_split:
            units.append(
                UtteranceUnit(
                    id=len(units) + 1,
                    start=round(cur_start, 3),
                    end=round(cur_end, 3),
                    text="".join(cur_parts).strip(),
                )
            )
            cur_start, cur_end, cur_parts = w_start, w_end, [w_txt]
        else:
            cur_end = max(cur_end, w_end)
            if cur_parts and cur_parts[-1][-1].isascii() and w_txt[0].isascii():
                cur_parts.append(" " + w_txt)
            else:
                cur_parts.append(w_txt)

    if cur_parts:
        units.append(
            UtteranceUnit(
                id=len(units) + 1,
                start=round(cur_start, 3),
                end=round(cur_end, 3),
                text="".join(cur_parts).strip(),
            )
        )

    if srt_out_path:
        write_srt(units, srt_out_path)

    return units, model_ref, audio_array


def _extract_json_object(raw: str) -> Dict[str, Any]:
    """Robustly parse JSON from LLM response (strips <think> blocks and markdown fences)."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"LLM did not return a JSON object: {cleaned[:200]}")
    return json.loads(cleaned[start : end + 1])


def review_units_with_llm(
    units: List[UtteranceUnit],
    base_url: str = DEFAULT_LLM_BASE_URL,
    model_name: str = DEFAULT_LLM_MODEL,
    api_key: str = "local",
    instruction: str = "",
    timeout_sec: int = 120,
) -> Tuple[List[int], List[int], List[Dict[str, Any]]]:
    """Ask local Qwen4-35B-A3B which utterance IDs to keep and where topic transitions happen."""
    if not units:
        return [], [], []

    transcript_lines = [
        f"[{u.id}] ({u.start:.2f}s - {u.end:.2f}s): {u.text}" for u in units
    ]
    user_extra = instruction.strip() or "删除明显口癖、卡壳和重录NG段，保留自然流畅的最终表达。"

    system_prompt = (
        "你是一位顶级的中文口播与知识区视频精剪导演。你的任务是对带编号和时间戳的细粒度逐字稿做「语义去气口、去NG与节奏把控」审稿。\n"
        "剪辑原则：\n"
        "1. 删除明显的 NG / 重录段：同一句话说错、卡壳或重新组织语言再说了一遍，只保留说得最完整流畅的最终版。\n"
        "2. 删除无意义的口癖/填充词/结巴重复（如“嗯”、“啊”、“呃”、“那个”、“就是说”等）。\n"
        "3. 标记话题转折点（topic_break_ids）：如果某一段说完后接下来要切换新话题或进入设问/结论，将该段编号放入 topic_break_ids，剪辑器会在它后面多留一点自然呼吸感，避免像机关枪一样喘不过气。\n"
        "4. 不要过度删减正常语义内容！拿不准时优先保留，确保语句连贯自然。\n"
        "5. 必须只输出合法的 JSON 对象，格式严格为：\n"
        '{"keep_ids": [1, 2, 4], "topic_break_ids": [2], "drop_notes": [{"id": 3, "reason": "重录NG"}]}\n'
        "其中 keep_ids 和 topic_break_ids 必须来自输入编号且从小到大排列。"
    )

    user_prompt = (
        f"剪辑要求：{user_extra}\n\n"
        "以下是带编号的语音片段列表：\n"
        + "\n".join(transcript_lines)
        + "\n\n请输出 JSON："
    )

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

    content = resp_data["choices"][0]["message"]["content"]
    parsed = _extract_json_object(content)

    valid_ids = {u.id for u in units}
    keep_ids = sorted({int(i) for i in parsed.get("keep_ids", []) if int(i) in valid_ids})
    topic_breaks = sorted(
        {int(i) for i in parsed.get("topic_break_ids", []) if int(i) in valid_ids}
    )
    drop_notes = parsed.get("drop_notes", [])
    if not keep_ids:
        keep_ids = [u.id for u in units]
    return keep_ids, topic_breaks, drop_notes


def run_ai_jumpcut(
    input_path: str,
    target_fps: float = 30.0,
    whisper_model: str = "auto",
    language: Optional[str] = None,
    pacing: str = "balanced",
    min_pause_sec: Optional[float] = None,
    padding_sec: Optional[float] = None,
    merge_gap_sec: Optional[float] = None,
    rms_snap: bool = True,
    use_llm: bool = True,
    llm_base_url: str = DEFAULT_LLM_BASE_URL,
    llm_model: str = DEFAULT_LLM_MODEL,
    llm_api_key: str = "local",
    instruction: str = "",
    output_dir: str = "",
    progress_cb=None,
) -> Dict[str, Any]:
    """Full v2 pipeline: faster-whisper + 10ms RMS snapping + local Qwen4 semantic & pacing review."""
    def _prog(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    preset = PACING_PRESETS.get(pacing, PACING_PRESETS["balanced"])
    eff_min_pause = preset["min_pause"] if min_pause_sec is None else min_pause_sec
    eff_padding = preset["padding"] if padding_sec is None else padding_sec
    eff_merge_gap = preset["merge_gap"] if merge_gap_sec is None else merge_gap_sec
    topic_extra_tail = preset["topic_extra_tail"]

    _prog("1/4 提取音频并加载 Whisper...")
    info = probe_media(input_path)
    cache_dir = (
        Path(output_dir).resolve()
        if output_dir
        else (Path(input_path).resolve().parent / "_ai_studio_cache")
    )
    srt_path = cache_dir / f"{Path(input_path).stem}_whisper.srt"

    _prog("1/4 Whisper 正在细粒度转录...")
    units, model_used, audio_array = transcribe_to_units(
        input_path=input_path,
        model_choice=whisper_model,
        language=language,
        min_pause_sec=eff_min_pause,
        srt_out_path=srt_path,
    )

    if not units:
        plan = build_plan_dict(info, [SpeechSegment(0.0, info.duration)], target_fps=target_fps)
        return {
            "plan": plan,
            "whisper_model": model_used,
            "srt_path": "",
            "llm_used": False,
            "llm_note": "未识别到人声语音",
            "unit_count": 0,
            "dropped_count": 0,
            "drop_notes": [],
        }

    keep_ids = [u.id for u in units]
    topic_breaks: List[int] = []
    drop_notes: List[Dict[str, Any]] = []
    llm_used = False
    llm_note = "纯 Whisper + VAD"

    if use_llm:
        _prog(f"2/4 Qwen4 语义审稿与节奏规划 ({len(units)} 句)...")
        try:
            keep_ids, topic_breaks, drop_notes = review_units_with_llm(
                units=units,
                base_url=llm_base_url,
                model_name=llm_model,
                api_key=llm_api_key,
                instruction=instruction,
            )
            llm_used = True
            llm_note = f"Qwen4 语义审稿 ({llm_model})"
        except (urllib.error.URLError, TimeoutError, Exception) as exc:
            llm_used = False
            llm_note = f"LLM 不可用，已自动降级为 Whisper+VAD ({exc})"

    keep_set = set(keep_ids)
    topic_set = set(topic_breaks)
    kept_units = [u for u in units if u.id in keep_set]

    # Build raw segments from kept units (add extra natural breath tail at topic transitions)
    raw_segments: List[SpeechSegment] = []
    for idx, u in enumerate(kept_units):
        next_start = kept_units[idx + 1].start if idx + 1 < len(kept_units) else info.duration
        extra_tail = 0.0
        if u.id in topic_set:
            avail_gap = max(0.0, next_start - u.end)
            extra_tail = min(topic_extra_tail, max(0.0, avail_gap - eff_padding))
        raw_segments.append(
            SpeechSegment(
                start=max(0.0, u.start),
                end=min(info.duration, u.end + extra_tail),
            )
        )

    # 10ms RMS acoustic boundary snapping + internal silence valley splitting
    if rms_snap:
        _prog("3/4 10ms 声学波形劈气口与贴边...")
        rms, thresh, frame_sec = _compute_rms_envelope(audio_array)
        split_segs = _split_internal_silences_with_rms(
            segments=raw_segments,
            rms=rms,
            thresh=thresh,
            frame_sec=frame_sec,
            min_pause_sec=eff_min_pause,
            padding_sec=eff_padding,
            duration=info.duration,
        )
        refined = _snap_boundaries_with_rms(
            segments=split_segs,
            rms=rms,
            thresh=thresh,
            frame_sec=frame_sec,
            duration=info.duration,
            padding_sec=eff_padding,
        )
    else:
        refined = [
            SpeechSegment(
                max(0.0, s.start - eff_padding),
                min(info.duration, s.end + eff_padding),
            )
            for s in raw_segments
        ]

    # Merge closely spaced segments to avoid micro-cuts
    merged: List[SpeechSegment] = []
    for seg in refined:
        if merged and seg.start <= merged[-1].end + eff_merge_gap:
            merged[-1].end = max(merged[-1].end, seg.end)
        else:
            merged.append(SpeechSegment(seg.start, seg.end))

    _prog("4/4 正在写入时间线...")
    plan = build_plan_dict(info, merged, target_fps=target_fps)
    return {
        "plan": plan,
        "pacing": pacing,
        "rms_snapped": rms_snap,
        "whisper_model": model_used,
        "srt_path": str(srt_path),
        "llm_used": llm_used,
        "llm_note": llm_note,
        "unit_count": len(units),
        "kept_unit_count": len(kept_units),
        "dropped_count": len(units) - len(kept_units),
        "topic_break_ids": topic_breaks,
        "drop_notes": drop_notes,
        "units": [asdict(u) for u in units],
    }
