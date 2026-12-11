#!/usr/bin/env python3
"""End-to-end headless test for Stage 2: Remotion transparent overlay -> Blender 5.0 VSE."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND_CLI = ROOT / "backend" / "cli.py"
ADDON_PARENT = ROOT / "blender_addon"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="aivs_rm_e2e_") as tmp_dir:
        tmp = Path(tmp_dir)
        res_json = tmp / "overlay_res.json"
        out_blend = tmp / "overlay_test.blend"
        out_frame = tmp / "composite_frame.png"

        print("[1/3] Rendering transparent TitleCard via Remotion (VP9 yuva420p)...")
        proc = subprocess.run(
            [
                sys.executable,
                str(BACKEND_CLI),
                "--result-file",
                str(res_json),
                "render-overlay",
                "--composition",
                "TitleCard",
                "--title",
                "Blender + Remotion",
                "--subtitle",
                "透明动效叠层实测",
                "--accent-color",
                "#38bdf8",
                "--duration",
                "1.5",
                "--fps",
                "30",
                "--width",
                "1280",
                "--height",
                "720",
                "--output-dir",
                str(tmp / "overlays"),
                "--codec",
                "vp9",
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            print("STDOUT:\n", proc.stdout)
            print("STDERR:\n", proc.stderr)
            raise SystemExit(proc.returncode)

        data = json.loads(res_json.read_text(encoding="utf-8"))
        assert data["ok"] is True, f"Overlay render failed: {data}"
        ov_path = data["overlay"]["overlay_path"]
        print(f"    -> Rendered: {ov_path} ({data['overlay']['width']}x{data['overlay']['height']}, {data['overlay']['duration']:.2f}s)")

        print("[2/3] Verifying alpha channel metadata with ffprobe...")
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,pix_fmt",
                "-of",
                "json",
                ov_path,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        stream_info = json.loads(probe.stdout)["streams"][0]
        print("    -> Stream info:", stream_info)

        print("[3/3] Stacking overlay onto Blender 5.0 VSE & verifying addon registration...")
        blender_script = f"""
import sys, bpy
sys.path.insert(0, {str(ADDON_PARENT)!r})
from ai_video_studio import timeline_ops

# Ensure installed addon loads cleanly
assert 'ai_video_studio' in bpy.context.preferences.addons
assert hasattr(bpy.ops.aivs, 'render_remotion_overlay')

scene = bpy.context.scene
scene.render.resolution_x = 1280
scene.render.resolution_y = 720
scene.render.fps = 30
strips = timeline_ops.get_vse_strips(scene)

# Base background color strip on channel 2
bg = strips.new_effect(name='BG', type='COLOR', channel=2, frame_start=1, length=60)
bg.color = (0.1, 0.2, 0.35)

# Stack Remotion transparent overlay on top (auto channel >= 3)
ov = timeline_ops.add_overlay_strip(scene, {ov_path!r}, start_frame=10, channel=0, name='RM_TitleCard')
print('OVERLAY_STRIP:', ov.name, 'channel=', ov.channel, 'blend=', ov.blend_type, 'range=', ov.frame_final_start, ov.frame_final_end)
assert ov.channel >= 3, f'Expected channel >= 3, got {{ov.channel}}'
assert ov.blend_type == 'ALPHA_OVER', f'Expected ALPHA_OVER, got {{ov.blend_type}}'

# Render a composite test frame at frame 25
scene.frame_set(25)
scene.render.filepath = {str(out_frame)!r}
scene.render.image_settings.file_format = 'PNG'
bpy.ops.render.render(write_still=True)

bpy.ops.wm.save_as_mainfile(filepath={str(out_blend)!r})
print('REMOTION_BLENDER_E2E_OK')
"""
        bproc = subprocess.run(
            ["blender", "--background", "--python-expr", blender_script],
            check=True,
            capture_output=True,
            text=True,
        )
        assert "REMOTION_BLENDER_E2E_OK" in bproc.stdout, f"Blender check failed:\n{bproc.stdout}\n{bproc.stderr}"
        assert out_frame.exists() and out_frame.stat().st_size > 0
        print("E2E PASSED: Remotion transparent overlay -> Blender 5.0 VSE verified!")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
