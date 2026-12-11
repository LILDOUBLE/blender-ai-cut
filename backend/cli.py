#!/usr/bin/env python3
"""Unified CLI entrypoint for the AI Video Studio external worker.

Invoked asynchronously by the Blender addon (or directly from terminal / AI agents).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Ensure project root is on sys.path when invoked as a script
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.agent_ops import plan_agent_actions
from backend.ai_jumpcut import DEFAULT_LLM_BASE_URL, DEFAULT_LLM_MODEL, run_ai_jumpcut
from backend.broll_ops import plan_broll_placements
from backend.director_ops import plan_and_render_director
from backend.media_ops import (
    SpeechSegment,
    build_plan_dict,
    denoise_voice_track,
    detect_speech_segments,
    detect_voice_activity_intervals,
    ingest_media,
    normalize_audio_track,
    probe_media,
)
from backend.remotion_ops import VALID_COMPOSITIONS, render_overlay
from backend.render_ops import export_mp4_parallel
from backend.subtitle_ops import generate_dynamic_subtitles, rerender_subtitles_from_cues
from backend.tts_ops import DEFAULT_TTS_BASE_URL, DEFAULT_TTS_VOICE, synthesize_local_dub


def cmd_probe(args: argparse.Namespace) -> dict:
    info = probe_media(args.input)
    return {"ok": True, "action": "probe", "media": info.__dict__}


def cmd_ingest(args: argparse.Namespace) -> dict:
    out_dir = args.output_dir or str(Path(args.input).resolve().parent / "_ai_studio_cache")
    info = ingest_media(
        input_path=args.input,
        output_dir=out_dir,
        target_fps=args.fps,
        normalize_audio=args.normalize_audio,
        force_transcode=args.force_transcode,
    )
    segments = [SpeechSegment(0.0, info.duration)]
    plan = build_plan_dict(info, segments, target_fps=args.fps)
    return {"ok": True, "action": "ingest", "plan": plan}


def cmd_jumpcut(args: argparse.Namespace) -> dict:
    media_path = args.input
    if args.ingest:
        out_dir = args.output_dir or str(Path(args.input).resolve().parent / "_ai_studio_cache")
        ingested = ingest_media(
            input_path=args.input,
            output_dir=out_dir,
            target_fps=args.fps,
            normalize_audio=args.normalize_audio,
            force_transcode=args.force_transcode,
        )
        media_path = ingested.path

    info, segments = detect_speech_segments(
        input_path=media_path,
        noise_db=args.noise_db,
        min_silence_sec=args.min_silence,
        padding_sec=args.padding,
        min_keep_sec=args.min_keep,
    )
    plan = build_plan_dict(info, segments, target_fps=args.fps)
    return {"ok": True, "action": "jumpcut", "plan": plan}


def cmd_normalize_audio(args: argparse.Namespace) -> dict:
    out_dir = args.output_dir or str(Path(args.input).resolve().parent / "_ai_studio_cache")
    info = normalize_audio_track(
        input_path=args.input,
        output_dir=out_dir,
        target_i=args.target_lufs,
    )
    return {"ok": True, "action": "normalize-audio", "audio": info.__dict__}


def cmd_ai_jumpcut(args: argparse.Namespace) -> dict:
    def _report_progress(msg: str) -> None:
        if args.progress_file:
            try:
                Path(args.progress_file).write_text(msg, encoding="utf-8")
            except Exception:
                pass

    res = run_ai_jumpcut(
        input_path=args.input,
        target_fps=args.fps,
        whisper_model=args.whisper_model,
        language=args.language or None,
        pacing=args.pacing,
        min_pause_sec=args.min_pause,
        padding_sec=args.padding,
        merge_gap_sec=args.merge_gap,
        rms_snap=not args.no_rms_snap,
        use_llm=not args.no_llm,
        llm_base_url=args.llm_base_url,
        llm_model=args.llm_model,
        llm_api_key=args.llm_api_key,
        instruction=args.instruction,
        output_dir=args.output_dir,
        progress_cb=_report_progress,
    )
    return {"ok": True, "action": "ai-jumpcut", **res}


def cmd_denoise_voice(args: argparse.Namespace) -> dict:
    out_dir = args.output_dir or str(Path(args.input).resolve().parent / "_ai_studio_cache")
    info = denoise_voice_track(
        input_path=args.input,
        output_dir=out_dir,
        denoise_mix=args.denoise_mix,
        target_i=args.target_lufs,
    )
    return {"ok": True, "action": "denoise-voice", "audio": info.__dict__}


def cmd_director_plan(args: argparse.Namespace) -> dict:
    def _report_progress(msg: str) -> None:
        if args.progress_file:
            try:
                Path(args.progress_file).write_text(msg, encoding="utf-8")
            except Exception:
                pass

    res = plan_and_render_director(
        audio_path=args.input,
        fps=args.fps,
        width=args.width,
        height=args.height,
        codec=args.codec,
        whisper_model=args.whisper_model,
        llm_base_url=args.llm_base_url,
        llm_model=args.llm_model,
        llm_api_key=args.llm_api_key,
        max_overlays=args.max_overlays,
        output_dir=args.output_dir,
        progress_cb=_report_progress,
    )
    return {"ok": True, "action": "director-plan", "director": res}


def cmd_bgm_duck(args: argparse.Namespace) -> dict:
    intervals = detect_voice_activity_intervals(
        input_path=args.input,
        min_speech_sec=args.min_speech,
        merge_gap_sec=args.merge_gap,
    )
    return {"ok": True, "action": "bgm-duck", "intervals": intervals, "count": len(intervals)}


def cmd_rerender_subtitles(args: argparse.Namespace) -> dict:
    def _report_progress(msg: str) -> None:
        if args.progress_file:
            try:
                Path(args.progress_file).write_text(msg, encoding="utf-8")
            except Exception:
                pass

    sub_res = rerender_subtitles_from_cues(
        cues_json_path=args.cues_json,
        fps=args.fps,
        width=args.width,
        height=args.height,
        style=args.style,
        font_family=args.font_family,
        accent_color=args.accent_color,
        font_size=args.font_size,
        codec=args.codec,
        output_dir=args.output_dir,
        progress_cb=_report_progress,
    )
    return {"ok": True, "action": "rerender-subtitles", "subtitles": sub_res}


def cmd_agent_edit(args: argparse.Namespace) -> dict:
    def _report_progress(msg: str) -> None:
        if args.progress_file:
            try:
                Path(args.progress_file).write_text(msg, encoding="utf-8")
            except Exception:
                pass

    snapshot = json.loads(Path(args.snapshot_file).read_text(encoding="utf-8"))
    res = plan_agent_actions(
        instruction=args.instruction,
        timeline_snapshot=snapshot,
        llm_base_url=args.llm_base_url,
        llm_model=args.llm_model,
        llm_api_key=args.llm_api_key,
        overlay_codec=args.codec,
        progress_cb=_report_progress,
    )
    return {"ok": True, "action": "agent-edit", "agent": res}


def cmd_tts_dub(args: argparse.Namespace) -> dict:
    def _report_progress(msg: str) -> None:
        if args.progress_file:
            try:
                Path(args.progress_file).write_text(msg, encoding="utf-8")
            except Exception:
                pass

    res = synthesize_local_dub(
        text=args.text,
        voice=args.voice,
        base_url=args.tts_base_url,
        api_key=args.tts_api_key,
        output_dir=args.output_dir,
        normalize=not args.no_normalize,
        progress_cb=_report_progress,
    )
    return {"ok": True, "action": "tts-dub", "dub": res}


def cmd_auto_pipeline(args: argparse.Namespace) -> dict:
    """One-click pipeline: RNNoise denoise -> AI semantic jumpcut -> optional B-roll."""
    def _report_progress(msg: str) -> None:
        if args.progress_file:
            try:
                Path(args.progress_file).write_text(msg, encoding="utf-8")
            except Exception:
                pass

    out_dir = args.output_dir or str(Path(args.input).resolve().parent / "_ai_studio_cache")
    _report_progress("1/3 RNNoise 神经网络保真降噪...")
    clean_audio = denoise_voice_track(
        input_path=args.input,
        output_dir=out_dir,
        denoise_mix=args.denoise_mix,
        target_i=args.target_lufs,
    )

    _report_progress("2/3 Whisper + Qwen4 语义去气口...")
    jc = run_ai_jumpcut(
        input_path=clean_audio.path,
        target_fps=args.fps,
        whisper_model=args.whisper_model,
        pacing=args.pacing,
        rms_snap=True,
        use_llm=not args.no_llm,
        llm_base_url=args.llm_base_url,
        llm_model=args.llm_model,
        llm_api_key=args.llm_api_key,
        instruction=args.instruction,
        output_dir=out_dir,
        progress_cb=_report_progress,
    )
    # Point video path back to original media while providing denoised audio path separately
    jc["clean_audio_path"] = clean_audio.path
    jc["plan"]["media"]["path"] = str(Path(args.input).resolve())
    return {"ok": True, "action": "auto-pipeline", **jc}


def cmd_match_broll(args: argparse.Namespace) -> dict:
    def _report_progress(msg: str) -> None:
        if args.progress_file:
            try:
                Path(args.progress_file).write_text(msg, encoding="utf-8")
            except Exception:
                pass

    res = plan_broll_placements(
        audio_path=args.input,
        broll_dir=args.broll_dir,
        cues_json_path=args.cues_json,
        max_items=args.max_items,
        whisper_model=args.whisper_model,
        llm_base_url=args.llm_base_url,
        llm_model=args.llm_model,
        llm_api_key=args.llm_api_key,
        progress_cb=_report_progress,
    )
    return {"ok": True, "action": "match-broll", "broll": res}


def cmd_export_mp4(args: argparse.Namespace) -> dict:
    def _report_progress(msg: str) -> None:
        if args.progress_file:
            try:
                Path(args.progress_file).write_text(msg, encoding="utf-8")
            except Exception:
                pass

    res = export_mp4_parallel(
        blend_file=args.blend,
        output_mp4=args.output,
        frame_start=args.frame_start,
        frame_end=args.frame_end,
        workers=args.workers,
        blender_bin=args.blender_bin,
        progress_cb=_report_progress,
    )
    return {"ok": True, "action": "export-mp4", "export": res}


def cmd_generate_subtitles(args: argparse.Namespace) -> dict:
    def _report_progress(msg: str) -> None:
        if args.progress_file:
            try:
                Path(args.progress_file).write_text(msg, encoding="utf-8")
            except Exception:
                pass

    sub_res = generate_dynamic_subtitles(
        audio_path=args.input,
        fps=args.fps,
        width=args.width,
        height=args.height,
        duration_sec=args.duration,
        style=args.style,
        font_family=args.font_family,
        accent_color=args.accent_color,
        font_size=args.font_size,
        max_chars=args.max_chars,
        codec=args.codec,
        whisper_model=args.whisper_model,
        use_llm_fix=not args.no_llm,
        llm_base_url=args.llm_base_url,
        llm_model=args.llm_model,
        llm_api_key=args.llm_api_key,
        output_dir=args.output_dir,
        progress_cb=_report_progress,
    )
    return {"ok": True, "action": "generate-subtitles", "subtitles": sub_res}


def cmd_render_overlay(args: argparse.Namespace) -> dict:
    overlay = render_overlay(
        composition=args.composition,
        title=args.title,
        subtitle=args.subtitle,
        accent_color=args.accent_color,
        duration_sec=args.duration,
        fps=args.fps,
        width=args.width,
        height=args.height,
        output_dir=args.output_dir,
        codec=args.codec,
    )
    return {"ok": True, "action": "render-overlay", "overlay": overlay}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI Video Studio Backend Worker")
    parser.add_argument("--result-file", help="Optional path to write JSON output")
    parser.add_argument("--progress-file", default="", help="Optional path to write live progress text")
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="Inspect media metadata")
    p_probe.add_argument("--input", required=True)
    p_probe.set_defaults(func=cmd_probe)

    p_ingest = sub.add_parser("ingest", help="Normalize media FPS and loudness")
    p_ingest.add_argument("--input", required=True)
    p_ingest.add_argument("--output-dir", default="")
    p_ingest.add_argument("--fps", type=float, default=30.0)
    p_ingest.add_argument("--normalize-audio", action="store_true")
    p_ingest.add_argument("--force-transcode", action="store_true")
    p_ingest.set_defaults(func=cmd_ingest)

    p_jc = sub.add_parser("jumpcut", help="Detect silences and output jumpcut edit plan")
    p_jc.add_argument("--input", required=True)
    p_jc.add_argument("--output-dir", default="")
    p_jc.add_argument("--fps", type=float, default=30.0)
    p_jc.add_argument("--ingest", action="store_true", help="Normalize media before jumpcut")
    p_jc.add_argument("--normalize-audio", action="store_true")
    p_jc.add_argument("--force-transcode", action="store_true")
    p_jc.add_argument("--noise-db", type=float, default=-35.0)
    p_jc.add_argument("--min-silence", type=float, default=0.45)
    p_jc.add_argument("--padding", type=float, default=0.08)
    p_jc.add_argument("--min-keep", type=float, default=0.15)
    p_jc.set_defaults(func=cmd_jumpcut)

    p_na = sub.add_parser("normalize-audio", help="Fast audio-only loudness normalization to WAV")
    p_na.add_argument("--input", required=True)
    p_na.add_argument("--output-dir", default="")
    p_na.add_argument("--target-lufs", type=float, default=-16.0)
    p_na.set_defaults(func=cmd_normalize_audio)

    p_ai = sub.add_parser(
        "ai-jumpcut",
        help="Semantic jumpcut using local faster-whisper + local Qwen4 LLM",
    )
    p_ai.add_argument("--input", required=True)
    p_ai.add_argument("--output-dir", default="")
    p_ai.add_argument("--fps", type=float, default=30.0)
    p_ai.add_argument("--whisper-model", default="auto")
    p_ai.add_argument("--language", default="")
    p_ai.add_argument("--pacing", choices=("tight", "balanced", "relaxed", "custom"), default="balanced")
    p_ai.add_argument("--min-pause", type=float, default=None)
    p_ai.add_argument("--padding", type=float, default=None)
    p_ai.add_argument("--merge-gap", type=float, default=None)
    p_ai.add_argument("--no-rms-snap", action="store_true")
    p_ai.add_argument("--no-llm", action="store_true")
    p_ai.add_argument("--llm-base-url", default=DEFAULT_LLM_BASE_URL)
    p_ai.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    p_ai.add_argument("--llm-api-key", default="local")
    p_ai.add_argument("--instruction", default="")
    p_ai.set_defaults(func=cmd_ai_jumpcut)

    p_ov = sub.add_parser("render-overlay", help="Render a transparent Remotion overlay video")
    p_ov.add_argument("--composition", choices=VALID_COMPOSITIONS, default="TitleCard")
    p_ov.add_argument("--title", required=True)
    p_ov.add_argument("--subtitle", default="")
    p_ov.add_argument("--accent-color", default="#38bdf8")
    p_ov.add_argument("--duration", type=float, default=3.0)
    p_ov.add_argument("--fps", type=float, default=30.0)
    p_ov.add_argument("--width", type=int, default=1920)
    p_ov.add_argument("--height", type=int, default=1080)
    p_ov.add_argument("--output-dir", default="")
    p_ov.add_argument("--codec", choices=("vp9", "prores"), default="vp9")
    p_ov.set_defaults(func=cmd_render_overlay)

    p_sub = sub.add_parser("generate-subtitles", help="Generate AI-corrected Remotion dynamic subtitles")
    p_sub.add_argument("--input", required=True)
    p_sub.add_argument("--output-dir", default="")
    p_sub.add_argument("--fps", type=float, default=30.0)
    p_sub.add_argument("--width", type=int, default=1920)
    p_sub.add_argument("--height", type=int, default=1080)
    p_sub.add_argument("--duration", type=float, default=0.0)
    p_sub.add_argument("--style", choices=("clean_cinema", "bili_pop", "glass_pill"), default="clean_cinema")
    p_sub.add_argument("--font-family", default="Noto Sans CJK SC")
    p_sub.add_argument("--accent-color", default="#fbbf24")
    p_sub.add_argument("--font-size", type=int, default=52)
    p_sub.add_argument("--max-chars", type=int, default=16)
    p_sub.add_argument("--codec", choices=("vp9", "prores"), default="vp9")
    p_sub.add_argument("--whisper-model", default="auto")
    p_sub.add_argument("--no-llm", action="store_true")
    p_sub.add_argument("--llm-base-url", default=DEFAULT_LLM_BASE_URL)
    p_sub.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    p_sub.add_argument("--llm-api-key", default="local")
    p_sub.set_defaults(func=cmd_generate_subtitles)

    p_dn = sub.add_parser("denoise-voice", help="Natural RNNoise neural voice denoise + loudnorm")
    p_dn.add_argument("--input", required=True)
    p_dn.add_argument("--output-dir", default="")
    p_dn.add_argument("--denoise-mix", type=float, default=0.65)
    p_dn.add_argument("--target-lufs", type=float, default=-16.0)
    p_dn.set_defaults(func=cmd_denoise_voice)

    p_dir = sub.add_parser("director-plan", help="Qwen4 visual director: auto zooms + Remotion overlays")
    p_dir.add_argument("--input", required=True)
    p_dir.add_argument("--output-dir", default="")
    p_dir.add_argument("--fps", type=float, default=30.0)
    p_dir.add_argument("--width", type=int, default=1920)
    p_dir.add_argument("--height", type=int, default=1080)
    p_dir.add_argument("--codec", choices=("vp9", "prores"), default="vp9")
    p_dir.add_argument("--whisper-model", default="auto")
    p_dir.add_argument("--llm-base-url", default=DEFAULT_LLM_BASE_URL)
    p_dir.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    p_dir.add_argument("--llm-api-key", default="local")
    p_dir.add_argument("--max-overlays", type=int, default=3)
    p_dir.set_defaults(func=cmd_director_plan)

    p_exp = sub.add_parser("export-mp4", help="Multi-core parallel Blender VSE MP4 export")
    p_exp.add_argument("--blend", required=True)
    p_exp.add_argument("--output", required=True)
    p_exp.add_argument("--frame-start", type=int, required=True)
    p_exp.add_argument("--frame-end", type=int, required=True)
    p_exp.add_argument("--workers", type=int, default=4)
    p_exp.add_argument("--blender-bin", default="blender")
    p_exp.set_defaults(func=cmd_export_mp4)

    p_duck = sub.add_parser("bgm-duck", help="Detect voice intervals for BGM auto-ducking")
    p_duck.add_argument("--input", required=True)
    p_duck.add_argument("--min-speech", type=float, default=0.2)
    p_duck.add_argument("--merge-gap", type=float, default=0.85)
    p_duck.set_defaults(func=cmd_bgm_duck)

    p_resub = sub.add_parser("rerender-subtitles", help="Re-render Remotion subtitles from edited cues JSON")
    p_resub.add_argument("--cues-json", required=True)
    p_resub.add_argument("--output-dir", default="")
    p_resub.add_argument("--fps", type=float, default=30.0)
    p_resub.add_argument("--width", type=int, default=1920)
    p_resub.add_argument("--height", type=int, default=1080)
    p_resub.add_argument("--style", choices=("clean_cinema", "bili_pop", "glass_pill"), default="clean_cinema")
    p_resub.add_argument("--font-family", default="Noto Sans CJK SC")
    p_resub.add_argument("--accent-color", default="#fbbf24")
    p_resub.add_argument("--font-size", type=int, default=52)
    p_resub.add_argument("--codec", choices=("vp9", "prores"), default="vp9")
    p_resub.set_defaults(func=cmd_rerender_subtitles)

    p_br = sub.add_parser("match-broll", help="Match local B-roll images/videos to timeline via Qwen4")
    p_br.add_argument("--input", required=True)
    p_br.add_argument("--broll-dir", required=True)
    p_br.add_argument("--cues-json", default="")
    p_br.add_argument("--max-items", type=int, default=5)
    p_br.add_argument("--whisper-model", default="auto")
    p_br.add_argument("--llm-base-url", default=DEFAULT_LLM_BASE_URL)
    p_br.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    p_br.add_argument("--llm-api-key", default="local")
    p_br.set_defaults(func=cmd_match_broll)

    p_ag = sub.add_parser("agent-edit", help="Natural-language VSE timeline agent via Qwen4")
    p_ag.add_argument("--instruction", required=True)
    p_ag.add_argument("--snapshot-file", required=True)
    p_ag.add_argument("--codec", choices=("vp9", "prores"), default="vp9")
    p_ag.add_argument("--llm-base-url", default=DEFAULT_LLM_BASE_URL)
    p_ag.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    p_ag.add_argument("--llm-api-key", default="local")
    p_ag.set_defaults(func=cmd_agent_edit)

    p_tts = sub.add_parser("tts-dub", help="Synthesize local TTS dubbing clip via Qwen3-TTS (:8189)")
    p_tts.add_argument("--text", required=True)
    p_tts.add_argument("--voice", default=DEFAULT_TTS_VOICE)
    p_tts.add_argument("--tts-base-url", default=DEFAULT_TTS_BASE_URL)
    p_tts.add_argument("--tts-api-key", default="local")
    p_tts.add_argument("--output-dir", default="")
    p_tts.add_argument("--no-normalize", action="store_true")
    p_tts.set_defaults(func=cmd_tts_dub)

    p_auto = sub.add_parser("auto-pipeline", help="One-click denoise + AI jumpcut pipeline")
    p_auto.add_argument("--input", required=True)
    p_auto.add_argument("--output-dir", default="")
    p_auto.add_argument("--fps", type=float, default=30.0)
    p_auto.add_argument("--denoise-mix", type=float, default=0.65)
    p_auto.add_argument("--target-lufs", type=float, default=-16.0)
    p_auto.add_argument("--pacing", choices=("tight", "balanced", "relaxed"), default="tight")
    p_auto.add_argument("--whisper-model", default="auto")
    p_auto.add_argument("--no-llm", action="store_true")
    p_auto.add_argument("--llm-base-url", default=DEFAULT_LLM_BASE_URL)
    p_auto.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    p_auto.add_argument("--llm-api-key", default="local")
    p_auto.add_argument("--instruction", default="")
    p_auto.set_defaults(func=cmd_auto_pipeline)

    args = parser.parse_args(argv)
    try:
        result = args.func(args)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
        payload = json.dumps(result, ensure_ascii=False, indent=2)
        if args.result_file:
            Path(args.result_file).write_text(payload, encoding="utf-8")
        print(payload, file=sys.stderr)
        return 1

    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.result_file:
        Path(args.result_file).write_text(payload, encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
