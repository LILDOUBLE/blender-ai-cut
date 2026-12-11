"""Multi-core parallel headless Blender VSE MP4 exporter (C)."""

from __future__ import annotations

import concurrent.futures
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple


def _render_chunk(
    blender_bin: str,
    blend_file: str,
    chunk_idx: int,
    f_start: int,
    f_end: int,
    out_mp4: Path,
) -> Tuple[int, Path]:
    py_expr = (
        "import bpy; s = bpy.context.scene; "
        "im = s.render.image_settings; "
        "setattr(im, 'media_type', 'VIDEO') if hasattr(im, 'media_type') else setattr(im, 'file_format', 'FFMPEG'); "
        "s.render.ffmpeg.format = 'MPEG4'; "
        "s.render.ffmpeg.codec = 'H264'; "
        "s.render.ffmpeg.constant_rate_factor = 'HIGH'; "
        "s.render.ffmpeg.ffmpeg_preset = 'GOOD'; "
        "s.render.ffmpeg.audio_codec = 'NONE'; "
        f"s.render.filepath = {str(out_mp4)!r}; "
        f"s.frame_start = {int(f_start)}; "
        f"s.frame_end = {int(f_end)}; "
        "bpy.ops.render.render(animation=True)"
    )
    cmd = [blender_bin, "--background", blend_file, "--python-expr", py_expr]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(
            f"Chunk {chunk_idx} ({f_start}-{f_end}) failed: {(proc.stderr or proc.stdout)[-400:]}"
        )
    return chunk_idx, out_mp4


def export_mp4_parallel(
    blend_file: str,
    output_mp4: str,
    frame_start: int,
    frame_end: int,
    workers: int = 4,
    blender_bin: str = "blender",
    progress_cb=None,
) -> Dict:
    """Split timeline frames across N headless Blender processes + mixdown audio + lossless FFmpeg mux."""
    def _prog(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    f_start = max(1, int(frame_start))
    f_end = max(f_start, int(frame_end))
    total_frames = f_end - f_start + 1
    n_workers = max(1, min(int(workers), total_frames, os.cpu_count() or 4))

    out_path = Path(output_mp4).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="aivs_export_") as tmp:
        tmp_dir = Path(tmp)
        audio_wav = tmp_dir / "mixdown.wav"

        _prog("1/3 正在混出整轨高保真音频...")
        mix_expr = (
            "import bpy; s = bpy.context.scene; "
            f"s.frame_start = {f_start}; s.frame_end = {f_end}; "
            f"bpy.ops.sound.mixdown(filepath={str(audio_wav)!r}, container='WAV', codec='PCM', mixrate=48000, channels='STEREO')"
        )
        subprocess.run(
            [blender_bin, "--background", blend_file, "--python-expr", mix_expr],
            check=True,
            capture_output=True,
            text=True,
        )

        # Build frame chunks
        step = total_frames // n_workers
        rem = total_frames % n_workers
        chunks: List[Tuple[int, int, int, Path]] = []
        cur = f_start
        for i in range(n_workers):
            length = step + (1 if i < rem else 0)
            c_end = cur + length - 1
            chunks.append((i, cur, c_end, tmp_dir / f"chunk_{i:02d}.mp4"))
            cur = c_end + 1

        _prog(f"2/3 {n_workers} 核并发渲染视频 ({total_frames} 帧)...")
        done_chunks: Dict[int, Path] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
            futs = [
                pool.submit(_render_chunk, blender_bin, blend_file, i, s, e, p)
                for i, s, e, p in chunks
            ]
            completed = 0
            for fut in concurrent.futures.as_completed(futs):
                idx, p = fut.result()
                done_chunks[idx] = p
                completed += 1
                _prog(f"2/3 并发渲染进度 {completed}/{n_workers} 段...")

        _prog("3/3 FFmpeg 无损合流并封装 MP4...")
        concat_txt = tmp_dir / "concat.txt"
        concat_txt.write_text(
            "\n".join(f"file '{done_chunks[i]}'" for i in range(n_workers)),
            encoding="utf-8",
        )

        mux_cmd = [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_txt),
        ]
        if audio_wav.exists() and audio_wav.stat().st_size > 100:
            mux_cmd += [
                "-i",
                str(audio_wav),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-shortest",
            ]
        else:
            mux_cmd += ["-c:v", "copy"]
        mux_cmd += ["-movflags", "+faststart", str(out_path)]
        subprocess.run(mux_cmd, check=True, capture_output=True, text=True)

    return {
        "output_mp4": str(out_path),
        "total_frames": total_frames,
        "workers": n_workers,
        "size_mb": round(out_path.stat().st_size / (1024 * 1024), 2),
    }
