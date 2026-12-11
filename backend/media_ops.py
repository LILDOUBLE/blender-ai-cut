"""Core FFmpeg / FFprobe media operations for AI Video Studio.

Zero third-party Python dependencies required for Stage 1 (uses stdlib + ffmpeg/ffprobe).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass
class MediaInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float
    has_video: bool
    has_audio: bool
    video_codec: str = ""
    audio_codec: str = ""


@dataclass
class SpeechSegment:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 30.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        den_f = float(den)
        return float(num) / den_f if den_f else 30.0
    return float(rate_str)


def probe_media(input_path: str) -> MediaInfo:
    """Inspect media file using ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        input_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout)

    fmt = data.get("format", {})
    streams = data.get("streams", [])

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration = float(fmt.get("duration") or 0.0)
    if duration <= 0.0 and video_stream and video_stream.get("duration"):
        duration = float(video_stream["duration"])
    if duration <= 0.0 and audio_stream and audio_stream.get("duration"):
        duration = float(audio_stream["duration"])

    width = int(video_stream.get("width", 1920)) if video_stream else 1920
    height = int(video_stream.get("height", 1080)) if video_stream else 1080
    fps = (
        _parse_fps(
            video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or "30/1"
        )
        if video_stream
        else 30.0
    )

    return MediaInfo(
        path=os.path.abspath(input_path),
        duration=duration,
        width=width,
        height=height,
        fps=round(fps, 4),
        has_video=video_stream is not None,
        has_audio=audio_stream is not None,
        video_codec=video_stream.get("codec_name", "") if video_stream else "",
        audio_codec=audio_stream.get("codec_name", "") if audio_stream else "",
    )


def ingest_media(
    input_path: str,
    output_dir: str,
    target_fps: float = 30.0,
    normalize_audio: bool = True,
    force_transcode: bool = False,
) -> MediaInfo:
    """Normalize media to CFR (constant frame rate) and optionally normalize audio loudness.

    This prevents A/V drift in Blender VSE when mixing variable-frame-rate phone/screen recordings.
    """
    src = Path(input_path).resolve()
    info = probe_media(str(src))

    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    fps_matches = abs(info.fps - target_fps) < 0.05
    if not force_transcode and fps_matches and not normalize_audio:
        return info

    suffix_parts = [f"cfr{int(round(target_fps))}"]
    if normalize_audio and info.has_audio:
        suffix_parts.append("norm")
    out_path = out_dir / f"{src.stem}_{'_'.join(suffix_parts)}.mp4"

    cmd = ["ffmpeg", "-y", "-i", str(src)]

    if info.has_video:
        cmd += [
            "-vf",
            f"fps={target_fps}",
            "-vsync",
            "cfr",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
        ]

    if info.has_audio:
        if normalize_audio:
            cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
        cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]

    cmd += ["-movflags", "+faststart", str(out_path)]
    subprocess.run(cmd, capture_output=True, text=True, check=True)

    return probe_media(str(out_path))


def normalize_audio_track(
    input_path: str,
    output_dir: str,
    target_i: float = -16.0,
) -> MediaInfo:
    """Extract and loudness-normalize audio to 48kHz WAV for fast in-place strip replacement."""
    src = Path(input_path).resolve()
    info = probe_media(str(src))
    if not info.has_audio:
        raise RuntimeError(f"No audio stream found in {src.name}")

    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{src.stem}_loudnorm.wav"

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-af",
        f"loudnorm=I={target_i}:TP=-1.5:LRA=11",
        "-c:a",
        "pcm_s16le",
        "-ar",
        "48000",
        str(out_path),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return probe_media(str(out_path))


def denoise_voice_track(
    input_path: str,
    output_dir: str,
    denoise_mix: float = 0.65,
    target_i: float = -16.0,
) -> MediaInfo:
    """Natural neural voice denoise using FFmpeg RNNoise (arnndn) with dry/wet mix to preserve vocal warmth."""
    src = Path(input_path).resolve()
    info = probe_media(str(src))
    if not info.has_audio:
        raise RuntimeError(f"No audio stream found in {src.name}")

    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{src.stem}_voice_clean.wav"

    mix = max(0.1, min(1.0, float(denoise_mix)))
    model_path = Path(__file__).resolve().parent / "models" / "rnnoise_bd.rnnn"

    filters = ["highpass=f=60"]
    if model_path.exists():
        # Escape path for FFmpeg filtergraph
        esc_model = str(model_path).replace("\\", "\\\\").replace(":", "\\:")
        filters.append(f"arnndn=m='{esc_model}':mix={mix:.2f}")
    else:
        # Gentle non-local means fallback (far more natural than aggressive FFT subtraction)
        filters.append("anlmdn=s=0.0005:p=0.002:r=0.002")

    filters.append(f"loudnorm=I={target_i}:TP=-1.5:LRA=11")
    af_chain = ",".join(filters)

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-af",
        af_chain,
        "-c:a",
        "pcm_s16le",
        "-ar",
        "48000",
        str(out_path),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return probe_media(str(out_path))


def detect_voice_activity_intervals(
    input_path: str,
    min_speech_sec: float = 0.2,
    merge_gap_sec: float = 0.85,
) -> List[Dict[str, float]]:
    """Detect speech-active intervals from a voice mixdown for smooth BGM auto-ducking."""
    import tempfile
    import wave
    import numpy as np

    with tempfile.TemporaryDirectory(prefix="aivs_duck_") as tmp:
        wav_path = Path(tmp) / "voice_16k.wav"
        subprocess.run(
            [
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
                str(wav_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        with wave.open(str(wav_path), "rb") as wf:
            frames = wf.readframes(wf.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0

    hop = 320  # 20ms at 16kHz
    n_frames = len(audio) // hop
    if n_frames <= 0:
        return []

    rms = np.sqrt(np.mean(audio[: n_frames * hop].reshape(n_frames, hop) ** 2, axis=1) + 1e-12)
    noise_floor = float(np.percentile(rms, 15))
    speech_ref = float(np.percentile(rms, 85))
    thresh = max(noise_floor * 2.5, speech_ref * 0.14, 0.005)
    frame_sec = hop / 16000.0

    raw: List[Tuple[float, float]] = []
    start_i: Optional[int] = None
    for i, val in enumerate(rms):
        if val >= thresh:
            if start_i is None:
                start_i = i
        else:
            if start_i is not None:
                s0, s1 = start_i * frame_sec, i * frame_sec
                if s1 - s0 >= min_speech_sec:
                    raw.append((s0, s1))
                start_i = None
    if start_i is not None:
        s0, s1 = start_i * frame_sec, n_frames * frame_sec
        if s1 - s0 >= min_speech_sec:
            raw.append((s0, s1))

    # Merge nearby speech bursts so BGM doesn't pump awkwardly between short pauses
    merged: List[Dict[str, float]] = []
    for s0, s1 in raw:
        if merged and s0 <= merged[-1]["end"] + merge_gap_sec:
            merged[-1]["end"] = round(max(merged[-1]["end"], s1), 3)
        else:
            merged.append({"start": round(s0, 3), "end": round(s1, 3)})
    return merged


_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9.]+)")


def detect_speech_segments(
    input_path: str,
    noise_db: float = -35.0,
    min_silence_sec: float = 0.45,
    padding_sec: float = 0.08,
    min_keep_sec: float = 0.15,
) -> Tuple[MediaInfo, List[SpeechSegment]]:
    """Detect non-silent (speech/active) intervals using FFmpeg silencedetect."""
    info = probe_media(input_path)
    if not info.has_audio or info.duration <= 0.0:
        return info, [SpeechSegment(0.0, info.duration)] if info.duration > 0 else []

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-i",
        input_path,
        "-af",
        f"silencedetect=noise={noise_db}dB:d={min_silence_sec}",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    log = proc.stderr

    silences: List[Tuple[float, float]] = []
    cur_start: Optional[float] = None
    for line in log.splitlines():
        m_start = _SILENCE_START_RE.search(line)
        if m_start:
            cur_start = float(m_start.group(1))
            continue
        m_end = _SILENCE_END_RE.search(line)
        if m_end and cur_start is not None:
            silences.append((cur_start, float(m_end.group(1))))
            cur_start = None

    if cur_start is not None:
        silences.append((cur_start, info.duration))

    if not silences:
        return info, [SpeechSegment(0.0, info.duration)]

    # Invert silences into raw active segments
    raw_keeps: List[SpeechSegment] = []
    cursor = 0.0
    for s_start, s_end in silences:
        if s_start > cursor:
            raw_keeps.append(SpeechSegment(cursor, s_start))
        cursor = max(cursor, s_end)
    if cursor < info.duration:
        raw_keeps.append(SpeechSegment(cursor, info.duration))

    # Apply padding and merge overlapping segments
    padded: List[SpeechSegment] = []
    for seg in raw_keeps:
        if seg.duration < min_keep_sec:
            continue
        p_start = max(0.0, seg.start - padding_sec)
        p_end = min(info.duration, seg.end + padding_sec)
        if padded and p_start <= padded[-1].end:
            padded[-1].end = max(padded[-1].end, p_end)
        else:
            padded.append(SpeechSegment(p_start, p_end))

    return info, padded


def build_plan_dict(
    info: MediaInfo,
    segments: List[SpeechSegment],
    target_fps: float,
) -> dict:
    """Create a software-agnostic edit plan JSON payload."""
    total_kept = sum(s.duration for s in segments)
    return {
        "schema_version": "1.0",
        "media": asdict(info),
        "target_fps": target_fps,
        "summary": {
            "original_duration": round(info.duration, 3),
            "kept_duration": round(total_kept, 3),
            "removed_duration": round(max(0.0, info.duration - total_kept), 3),
            "segment_count": len(segments),
        },
        "segments": [
            {
                "start": round(s.start, 4),
                "end": round(s.end, 4),
                "duration": round(s.duration, 4),
            }
            for s in segments
        ],
    }
