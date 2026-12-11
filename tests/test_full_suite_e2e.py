#!/usr/bin/env python3
"""Full-suite E2E test for A (Dynamic Subtitles) + B (AI Director) + C (Parallel MP4 Export) + D (Voice Denoise)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = str(ROOT / ".venv" / "bin" / "python3")
CLI = str(ROOT / "backend" / "cli.py")
REAL_AUDIO = os.environ.get("AIVS_TEST_AUDIO", sys.argv[1] if len(sys.argv) > 1 else "")


def run_cli(args: list[str], res_file: Path) -> dict:
    proc = subprocess.run(
        [VENV_PY, CLI, "--result-file", str(res_file), *args],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"CLI failed ({args[0]}):\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
    data = json.loads(res_file.read_text(encoding="utf-8"))
    assert data.get("ok") is True, f"CLI returned ok=False: {data}"
    return data


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="aivs_suite_") as td:
        tmp = Path(td)

        # 1. Test D: Voice Denoise
        print("[1/4] Testing D: Broadcast Voice Denoise...")
        d_res = run_cli(
            ["denoise-voice", "--input", REAL_AUDIO, "--output-dir", str(tmp / "denoise")],
            tmp / "d.json",
        )
        clean_wav = d_res["audio"]["path"]
        assert Path(clean_wav).exists()
        print("    -> Denoised WAV OK:", Path(clean_wav).name)

        # 2. Test A: Dynamic Subtitles (Whisper + Qwen4 typo fix + Remotion)
        print("[2/4] Testing A: AI-Corrected Remotion Dynamic Subtitles...")
        a_res = run_cli(
            [
                "generate-subtitles",
                "--input",
                clean_wav,
                "--output-dir",
                str(tmp / "subs"),
                "--fps",
                "24",
                "--width",
                "640",
                "--height",
                "360",
                "--duration",
                "5.0",
                "--codec",
                "vp9",
            ],
            tmp / "a.json",
        )
        sub_info = a_res["subtitles"]
        assert Path(sub_info["overlay_path"]).exists()
        cues = json.loads(Path(sub_info["cues_path"]).read_text(encoding="utf-8"))["cues"]
        print(f"    -> Subtitles OK: {sub_info['cue_count']} cues, Qwen4 fixed {sub_info['fixed_count']} lines")
        for c in cues[:4]:
            print(f"       [{c['id']}] {c['start']:.2f}-{c['end']:.2f}s: {c['text']}")

        # 3. Test B: AI Visual Director (Qwen4 zooms + auto Remotion overlay)
        print("[3/4] Testing B: Qwen4 AI Director (Auto Zoom + Overlay)...")
        b_res = run_cli(
            [
                "director-plan",
                "--input",
                clean_wav,
                "--output-dir",
                str(tmp / "dir"),
                "--fps",
                "24",
                "--width",
                "640",
                "--height",
                "360",
                "--max-overlays",
                "1",
                "--codec",
                "vp9",
            ],
            tmp / "b.json",
        )
        dir_info = b_res["director"]
        print(f"    -> Director OK: {dir_info['zoom_count']} zooms, {dir_info['overlay_count']} overlays")

        # 4. Build .blend in Blender 5.0 (verify addon + zoom + overlay) & Test C: Parallel MP4 Export
        print("[4/4] Testing C: Blender 5.0 Addon + Multi-Core Parallel MP4 Export...")
        snap_blend = tmp / "test_project.blend"
        out_mp4 = tmp / "final_export.mp4"
        bcode = f"""
import bpy
from ai_video_studio import timeline_ops

for op in ('inplace_ai_jumpcut', 'inplace_denoise_voice', 'generate_dynamic_subtitles', 'run_ai_director', 'fast_export_mp4'):
    assert hasattr(bpy.ops.aivs, op), f'Missing op: {{op}}'

s = bpy.context.scene
s.render.resolution_x, s.render.resolution_y, s.render.fps = 640, 360, 24
s.frame_start, s.frame_end = 1, 48
strips = timeline_ops.get_vse_strips(s)
bg = strips.new_effect('BG', 'COLOR', 2, 1, length=48)
bg.color = (0.08, 0.14, 0.25)
strips.new_sound('AUD', {clean_wav!r}, 1, 1)
timeline_ops.add_overlay_strip(s, {sub_info['overlay_path']!r}, start_frame=1, channel=3, name='SUB_Dynamic')
bpy.ops.wm.save_as_mainfile(filepath={str(snap_blend)!r})
print('BLEND_SNAP_OK')
"""
        bp = subprocess.run(["blender", "--background", "--python-expr", bcode], check=True, capture_output=True, text=True)
        assert "BLEND_SNAP_OK" in bp.stdout

        c_res = run_cli(
            [
                "export-mp4",
                "--blend",
                str(snap_blend),
                "--output",
                str(out_mp4),
                "--frame-start",
                "1",
                "--frame-end",
                "48",
                "--workers",
                "2",
            ],
            tmp / "c.json",
        )
        assert out_mp4.exists() and out_mp4.stat().st_size > 1000
        print(f"    -> Parallel Export OK: {c_res['export']}")
        print("FULL SUITE A+B+C+D PASSED 100%!")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
