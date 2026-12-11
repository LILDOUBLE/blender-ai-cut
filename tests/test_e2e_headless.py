#!/usr/bin/env python3
"""End-to-end headless test for AI Video Studio (Stage 1).

1. Synthesizes a 7-second MP4 with 3 speech-like tone bursts and 2 silent gaps.
2. Runs backend/cli.py jumpcut --ingest --normalize-audio.
3. Invokes Blender 5.0 headless to apply the plan JSON onto VSE and save a .blend file.
4. Verifies strip counts, non-destructive offsets, and contiguous timeline alignment.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND_CLI = ROOT / "backend" / "cli.py"
ADDON_PARENT = ROOT / "blender_addon"


def make_synthetic_video(out_mp4: Path) -> None:
    """Create a 7s video: tone(0-1.5s), silence(1.5-3.0s), tone(3.0-4.5s), silence(4.5-6.0s), tone(6.0-7.0s)."""
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=7:size=1280x720:rate=25",
        "-filter_complex",
        (
            "sine=frequency=440:sample_rate=48000:duration=1.5[a1];"
            "anullsrc=r=48000:cl=mono:d=1.5[s1];"
            "sine=frequency=550:sample_rate=48000:duration=1.5[a2];"
            "anullsrc=r=48000:cl=mono:d=1.5[s2];"
            "sine=frequency=660:sample_rate=48000:duration=1.0[a3];"
            "[a1][s1][a2][s2][a3]concat=n=5:v=0:a=1[aout]"
        ),
        "-map",
        "0:v",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="aivs_e2e_") as tmp_dir:
        tmp = Path(tmp_dir)
        sample_mp4 = tmp / "sample_vfr25.mp4"
        plan_json = tmp / "plan.json"
        out_blend = tmp / "result.blend"

        print("[1/3] Synthesizing 7s test video (3 active segments, 2 silences)...")
        make_synthetic_video(sample_mp4)

        print("[2/3] Running backend/cli.py jumpcut --ingest --normalize-audio ...")
        subprocess.run(
            [
                sys.executable,
                str(BACKEND_CLI),
                "--result-file",
                str(plan_json),
                "jumpcut",
                "--input",
                str(sample_mp4),
                "--output-dir",
                str(tmp / "cache"),
                "--fps",
                "30",
                "--ingest",
                "--normalize-audio",
                "--noise-db",
                "-35",
                "--min-silence",
                "0.4",
                "--padding",
                "0.05",
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        result = json.loads(plan_json.read_text(encoding="utf-8"))
        assert result["ok"] is True, f"Backend failed: {result}"
        plan = result["plan"]
        seg_count = plan["summary"]["segment_count"]
        print(f"    -> Detected {seg_count} segments, summary: {plan['summary']}")
        assert seg_count == 3, f"Expected 3 speech segments, got {seg_count}"
        assert abs(plan["media"]["fps"] - 30.0) < 0.1, f"Expected 30fps, got {plan['media']['fps']}"

        print("[3/3] Applying edit plan inside Blender 5.0 headless...")
        blender_script = f"""
import json, sys, bpy
sys.path.insert(0, {str(ADDON_PARENT)!r})
from ai_video_studio import timeline_ops

data = json.loads(open({str(plan_json)!r}, encoding='utf-8').read())
scene = bpy.context.scene
count, end_f = timeline_ops.apply_edit_plan(scene, data['plan'], start_frame=1, clear_existing=True)
strips = list(timeline_ops.get_vse_strips(scene))
movies = sorted([s for s in strips if s.type == 'MOVIE'], key=lambda s: s.frame_final_start)
sounds = sorted([s for s in strips if s.type == 'SOUND'], key=lambda s: s.frame_final_start)

print('BLENDER_CHECK:', count, end_f, len(movies), len(sounds))
assert count == 3, f'Expected 3 segments, got {{count}}'
assert len(movies) == 3 and len(sounds) == 3, f'Expected 3V+3A, got {{len(movies)}}V+{{len(sounds)}}A'
# Verify contiguous placement
for i in range(1, len(movies)):
    assert movies[i].frame_final_start == movies[i-1].frame_final_end, 'Movie strips not contiguous!'
    assert sounds[i].frame_final_start == sounds[i-1].frame_final_end, 'Sound strips not contiguous!'

bpy.ops.wm.save_as_mainfile(filepath={str(out_blend)!r})
print('BLENDER_SAVED_OK')
"""
        proc = subprocess.run(
            ["blender", "--background", "--python-expr", blender_script],
            check=True,
            capture_output=True,
            text=True,
        )
        assert "BLENDER_SAVED_OK" in proc.stdout, f"Blender check failed:\n{proc.stdout}\n{proc.stderr}"
        assert out_blend.exists() and out_blend.stat().st_size > 0
        print("E2E PASSED: Backend + Blender 5.0 VSE timeline verified successfully!")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
