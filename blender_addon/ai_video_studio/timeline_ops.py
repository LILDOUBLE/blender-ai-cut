"""Blender 5.0+ VSE timeline operations (non-destructive strip placement)."""

from __future__ import annotations

import os
from typing import Any, Dict, Tuple

import bpy


def get_vse_strips(scene: bpy.types.Scene):
    """Return the strips collection compatible with Blender 5.0+ and 4.x."""
    if not scene.sequence_editor:
        scene.sequence_editor_create()
    se = scene.sequence_editor
    if hasattr(se, "strips"):
        return se.strips
    return se.sequences


def configure_scene_from_plan(scene: bpy.types.Scene, plan: Dict[str, Any]) -> float:
    """Sync scene FPS and resolution with the edit plan."""
    media = plan.get("media", {})
    fps = float(plan.get("target_fps") or media.get("fps") or 30.0)
    fps_int = max(1, int(round(fps)))

    scene.render.fps = fps_int
    scene.render.fps_base = fps_int / fps if fps > 0 else 1.0

    width = int(media.get("width") or 1920)
    height = int(media.get("height") or 1080)
    if width > 0 and height > 0:
        scene.render.resolution_x = width
        scene.render.resolution_y = height
        scene.render.resolution_percentage = 100

    return fps


def _add_trimmed_strip(
    strips,
    is_video: bool,
    name: str,
    filepath: str,
    channel: int,
    timeline_cursor: int,
    trim_start_frames: int,
    keep_frames: int,
):
    """Add a movie or sound strip and trim it non-destructively so it starts at timeline_cursor."""
    # Place the un-trimmed strip earlier by trim_start_frames so frame_final_start lands on timeline_cursor
    raw_start = timeline_cursor - trim_start_frames
    if is_video:
        strip = strips.new_movie(
            name=name,
            filepath=filepath,
            channel=channel,
            frame_start=raw_start,
        )
    else:
        strip = strips.new_sound(
            name=name,
            filepath=filepath,
            channel=channel,
            frame_start=raw_start,
        )

    total_len = int(strip.frame_duration)
    offset_start = max(0, min(trim_start_frames, max(0, total_len - 1)))
    remaining = max(1, total_len - offset_start)
    actual_keep = max(1, min(keep_frames, remaining))
    offset_end = max(0, total_len - offset_start - actual_keep)

    strip.frame_offset_start = offset_start
    strip.frame_offset_end = offset_end
    return strip, actual_keep


def apply_edit_plan(
    scene: bpy.types.Scene,
    plan: Dict[str, Any],
    start_frame: int = 1,
    video_channel: int = 2,
    audio_channel: int = 1,
    clear_existing: bool = False,
) -> Tuple[int, int]:
    """Apply a software-agnostic edit plan JSON onto Blender VSE timeline.

    Returns (created_segment_count, final_end_frame).
    """
    media = plan.get("media", {})
    filepath = media.get("path", "")
    if not filepath or not os.path.exists(filepath):
        raise FileNotFoundError(f"Media file not found: {filepath}")

    has_video = bool(media.get("has_video", True))
    has_audio = bool(media.get("has_audio", True))
    segments = plan.get("segments", [])
    if not segments:
        return 0, start_frame

    fps = configure_scene_from_plan(scene, plan)
    strips = get_vse_strips(scene)

    if clear_existing:
        for s in list(strips):
            strips.remove(s)

    base_name = os.path.splitext(os.path.basename(filepath))[0]
    cursor = max(1, int(start_frame))
    created = 0

    for idx, seg in enumerate(segments, start=1):
        seg_start = float(seg["start"])
        seg_end = float(seg["end"])
        if seg_end <= seg_start:
            continue

        trim_start_frames = max(0, int(round(seg_start * fps)))
        keep_frames = max(1, int(round((seg_end - seg_start) * fps)))

        step_len = keep_frames
        if has_video:
            _, v_len = _add_trimmed_strip(
                strips=strips,
                is_video=True,
                name=f"{base_name}_V{idx:03d}",
                filepath=filepath,
                channel=video_channel,
                timeline_cursor=cursor,
                trim_start_frames=trim_start_frames,
                keep_frames=keep_frames,
            )
            step_len = v_len

        if has_audio:
            _, a_len = _add_trimmed_strip(
                strips=strips,
                is_video=False,
                name=f"{base_name}_A{idx:03d}",
                filepath=filepath,
                channel=audio_channel,
                timeline_cursor=cursor,
                trim_start_frames=trim_start_frames,
                keep_frames=step_len,
            )
            if not has_video:
                step_len = a_len

        cursor += step_len
        created += 1

    scene.frame_start = 1
    scene.frame_end = max(scene.frame_end if not clear_existing else 1, cursor - 1)
    return created, cursor - 1


def _find_free_overlay_channel(strips, start_frame: int, min_channel: int = 3) -> int:
    """Pick the lowest channel >= min_channel that does not overlap start_frame."""
    occupied = set()
    for s in strips:
        if s.frame_final_start <= start_frame < s.frame_final_end:
            occupied.add(int(s.channel))
    ch = max(1, int(min_channel))
    while ch in occupied:
        ch += 1
    return ch


def add_overlay_strip(
    scene: bpy.types.Scene,
    filepath: str,
    start_frame: int,
    channel: int = 0,
    name: str = "",
):
    """Place a transparent overlay video (WebM/ProRes with alpha) onto VSE with ALPHA_OVER."""
    if not filepath or not os.path.exists(filepath):
        raise FileNotFoundError(f"Overlay file not found: {filepath}")

    strips = get_vse_strips(scene)
    frame_in = max(1, int(start_frame))
    target_ch = (
        int(channel)
        if int(channel) > 0
        else _find_free_overlay_channel(strips, frame_in, min_channel=3)
    )
    strip_name = name or os.path.splitext(os.path.basename(filepath))[0]

    strip = strips.new_movie(
        name=strip_name,
        filepath=filepath,
        channel=target_ch,
        frame_start=frame_in,
    )
    strip.blend_type = "ALPHA_OVER"
    scene.frame_end = max(scene.frame_end, int(strip.frame_final_end))
    return strip


def find_strip_pair(scene: bpy.types.Scene):
    """Find the active/selected MovieStrip and its matching SoundStrip (or single strip).

    Returns a dict with keys: filepath, movie_strip, sound_strip, start_frame,
    duration_frames, offset_start_frames, video_channel, audio_channel.
    """
    se = scene.sequence_editor
    if not se:
        return None

    strips = list(get_vse_strips(scene))
    active = getattr(se, "active_strip", None) or getattr(se, "active_sequence", None)
    selected = [s for s in strips if getattr(s, "select", False)]

    primary = None
    if active and active.type in ("MOVIE", "SOUND"):
        primary = active
    else:
        for s in selected:
            if s.type in ("MOVIE", "SOUND"):
                primary = s
                break
    if primary is None:
        return None

    def _strip_path(s) -> str:
        if s.type == "MOVIE" and getattr(s, "filepath", ""):
            return os.path.abspath(bpy.path.abspath(s.filepath))
        if s.type == "SOUND" and getattr(s, "sound", None) and getattr(s.sound, "filepath", ""):
            return os.path.abspath(bpy.path.abspath(s.sound.filepath))
        return ""

    filepath = _strip_path(primary)
    if not filepath or not os.path.isfile(filepath):
        return None

    movie_strip = primary if primary.type == "MOVIE" else None
    sound_strip = primary if primary.type == "SOUND" else None

    # Auto-locate matching paired strip (same source file & aligned start frame)
    for s in strips:
        if s == primary:
            continue
        if movie_strip is None and s.type == "MOVIE":
            if (
                _strip_path(s) == filepath
                and abs(int(s.frame_final_start) - int(primary.frame_final_start)) <= 2
            ):
                movie_strip = s
        elif sound_strip is None and s.type == "SOUND":
            if (
                _strip_path(s) == filepath
                and abs(int(s.frame_final_start) - int(primary.frame_final_start)) <= 2
            ):
                sound_strip = s

    anchor = movie_strip or sound_strip
    return {
        "filepath": filepath,
        "movie_strip": movie_strip,
        "sound_strip": sound_strip,
        "movie_name": movie_strip.name if movie_strip else "",
        "sound_name": sound_strip.name if sound_strip else "",
        "start_frame": int(anchor.frame_final_start),
        "duration_frames": int(anchor.frame_final_duration),
        "offset_start_frames": int(anchor.frame_offset_start),
        "video_channel": int(movie_strip.channel) if movie_strip else 0,
        "audio_channel": int(sound_strip.channel) if sound_strip else 0,
    }


def _apply_micro_audio_fade(sound_strip, fade_frames: int = 1, base_volume: float = 1.0) -> None:
    """Insert 1-2 frame volume fade-in/out keyframes to eliminate hard-cut audio clicks/pops."""
    if fade_frames <= 0:
        return
    f_start = int(sound_strip.frame_final_start)
    f_end = int(sound_strip.frame_final_end)
    if f_end - f_start <= fade_frames * 2 + 1:
        return

    sound_strip.volume = 0.0
    sound_strip.keyframe_insert(data_path="volume", frame=f_start)
    sound_strip.volume = base_volume
    sound_strip.keyframe_insert(data_path="volume", frame=f_start + fade_frames)
    sound_strip.volume = base_volume
    sound_strip.keyframe_insert(data_path="volume", frame=f_end - fade_frames)
    sound_strip.volume = 0.0
    sound_strip.keyframe_insert(data_path="volume", frame=f_end)


def apply_inplace_jumpcut(
    scene: bpy.types.Scene,
    plan: Dict[str, Any],
    target_info: Dict[str, Any],
    micro_fade_frames: int = 1,
    audio_override_path: str = "",
) -> Tuple[int, int]:
    """Replace ONLY the target strip(s) in-place with jumpcut segments, leaving all other strips untouched."""
    strips = get_vse_strips(scene)
    fps = scene.render.fps / (scene.render.fps_base or 1.0)

    movie_name = target_info.get("movie_name", "")
    sound_name = target_info.get("sound_name", "")
    movie_strip = strips.get(movie_name) if movie_name else None
    sound_strip = strips.get(sound_name) if sound_name else None

    if not movie_strip and not sound_strip:
        raise RuntimeError("选中的目标片段已不存在，请重新选中后再试。")

    anchor = movie_strip or sound_strip
    origin_start = int(anchor.frame_final_start)
    v_ch = int(movie_strip.channel) if movie_strip else 0
    a_ch = int(sound_strip.channel) if sound_strip else 0
    orig_vol = float(getattr(sound_strip, "volume", 1.0)) if sound_strip else 1.0

    media_fps = float(plan.get("media", {}).get("fps") or fps)
    # If only this pair exists on the timeline and FPS mismatches, sync scene FPS to media FPS for perfect A/V sync
    total_media_strips = sum(1 for s in strips if s.type in ("MOVIE", "SOUND"))
    pair_count = (1 if movie_strip else 0) + (1 if sound_strip else 0)
    if movie_strip is not None and media_fps > 0 and abs(media_fps - fps) > 0.05 and total_media_strips <= pair_count:
        fps_int = max(1, int(round(media_fps)))
        scene.render.fps = fps_int
        scene.render.fps_base = fps_int / media_fps
        fps = media_fps

    # Use sound strip (scene FPS) if present, else movie strip (media FPS) to compute visible seconds
    if sound_strip:
        clip_in_sec = int(sound_strip.frame_offset_start) / fps
        clip_out_sec = (int(sound_strip.frame_offset_start) + int(sound_strip.frame_final_duration)) / fps
    else:
        clip_in_sec = int(movie_strip.frame_offset_start) / media_fps
        clip_out_sec = (int(movie_strip.frame_offset_start) + int(movie_strip.frame_final_duration)) / media_fps

    # Clamp speech segments to the strip's visible trimmed range
    clamped = []
    for seg in plan.get("segments", []):
        s0 = max(clip_in_sec, float(seg["start"]))
        s1 = min(clip_out_sec, float(seg["end"]))
        if s1 - s0 >= 0.05:
            clamped.append((s0, s1))

    if not clamped:
        return 0, origin_start

    media_path = plan.get("media", {}).get("path") or target_info["filepath"]
    base_name = os.path.splitext(os.path.basename(media_path))[0]

    # Remove only the targeted pair
    if movie_strip:
        strips.remove(movie_strip)
    if sound_strip:
        strips.remove(sound_strip)

    cursor = origin_start
    created = 0
    for idx, (s0, s1) in enumerate(clamped, start=1):
        trim_start_f = max(0, int(round(s0 * fps)))
        keep_f = max(1, int(round((s1 - s0) * fps)))
        step_len = keep_f

        if v_ch > 0:
            _, v_len = _add_trimmed_strip(
                strips=strips,
                is_video=True,
                name=f"{base_name}_JC_V{idx:03d}",
                filepath=media_path,
                channel=v_ch,
                timeline_cursor=cursor,
                trim_start_frames=trim_start_f,
                keep_frames=keep_f,
            )
            step_len = v_len

        if a_ch > 0:
            a_strip, a_len = _add_trimmed_strip(
                strips=strips,
                is_video=False,
                name=f"{base_name}_JC_A{idx:03d}",
                filepath=audio_override_path or media_path,
                channel=a_ch,
                timeline_cursor=cursor,
                trim_start_frames=trim_start_f,
                keep_frames=step_len,
            )
            a_strip.volume = orig_vol
            if micro_fade_frames > 0 and len(clamped) > 1:
                _apply_micro_audio_fade(a_strip, fade_frames=micro_fade_frames, base_volume=orig_vol)
            if v_ch == 0:
                step_len = a_len

        cursor += step_len
        created += 1

    # Auto-fit scene end frame to the rightmost strip so Spacebar plays the whole edit
    all_ends = [int(s.frame_final_end) for s in strips]
    if all_ends:
        scene.frame_start = 1
        scene.frame_end = max(1, max(all_ends) - 1)

    return created, cursor - 1


def replace_sound_strip_inplace(
    scene: bpy.types.Scene,
    new_audio_path: str,
    target_info: Dict[str, Any],
):
    """Replace the targeted sound strip in-place with a processed audio file (e.g. loudnorm), keeping exact trim & position."""
    if not os.path.isfile(new_audio_path):
        raise FileNotFoundError(f"Processed audio not found: {new_audio_path}")

    strips = get_vse_strips(scene)
    sound_name = target_info.get("sound_name", "")
    old_sound = strips.get(sound_name) if sound_name else None
    if not old_sound:
        raise RuntimeError("未找到对应的音频片段，请选中带声音的片段后再试。")

    origin_start = int(old_sound.frame_final_start)
    offset_start_f = int(old_sound.frame_offset_start)
    visible_dur_f = int(old_sound.frame_final_duration)
    a_ch = int(old_sound.channel)
    vol = float(getattr(old_sound, "volume", 1.0))

    strips.remove(old_sound)
    new_strip, _ = _add_trimmed_strip(
        strips=strips,
        is_video=False,
        name=f"{os.path.splitext(os.path.basename(new_audio_path))[0]}",
        filepath=new_audio_path,
        channel=a_ch,
        timeline_cursor=origin_start,
        trim_start_frames=offset_start_f,
        keep_frames=visible_dur_f,
    )
    new_strip.volume = vol
    return new_strip


def mixdown_timeline_audio(scene: bpy.types.Scene, out_wav: str) -> str:
    """Mix down current VSE timeline audio (frame_start..frame_end) to 16kHz mono WAV."""
    out_path = os.path.abspath(out_wav)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    bpy.ops.sound.mixdown(
        filepath=out_path,
        container="WAV",
        codec="PCM",
        mixrate=16000,
        channels="MONO",
    )
    return out_path


def apply_zoom_keyframes(scene: bpy.types.Scene, zooms: list[Dict[str, Any]]) -> int:
    """Apply smooth zoom-in keyframes onto main video strips covering each zoom time window."""
    if not zooms:
        return 0
    strips = list(get_vse_strips(scene))
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    f0 = int(scene.frame_start)
    applied = 0

    movie_strips = [
        s for s in strips
        if s.type == "MOVIE" and not s.name.startswith("RM_") and not s.name.startswith("SUB_")
    ]
    if not movie_strips:
        return 0

    for z in zooms:
        z_start = f0 + int(round(float(z["start"]) * fps))
        z_end = f0 + int(round(float(z["end"]) * fps))
        target_scale = float(z.get("scale", 1.12))
        ramp = max(4, min(12, (z_end - z_start) // 4))

        for ms in movie_strips:
            ms_s = int(ms.frame_final_start)
            ms_e = int(ms.frame_final_end)
            ov_s = max(ms_s, z_start)
            ov_e = min(ms_e, z_end)
            if ov_e - ov_s < ramp * 2 + 2:
                continue

            tr = ms.transform
            tr.scale_x = 1.0
            tr.scale_y = 1.0
            tr.keyframe_insert("scale_x", frame=ov_s)
            tr.keyframe_insert("scale_y", frame=ov_s)

            tr.scale_x = target_scale
            tr.scale_y = target_scale
            tr.keyframe_insert("scale_x", frame=ov_s + ramp)
            tr.keyframe_insert("scale_y", frame=ov_s + ramp)
            tr.keyframe_insert("scale_x", frame=ov_e - ramp)
            tr.keyframe_insert("scale_y", frame=ov_e - ramp)

            tr.scale_x = 1.0
            tr.scale_y = 1.0
            tr.keyframe_insert("scale_x", frame=ov_e)
            tr.keyframe_insert("scale_y", frame=ov_e)
            applied += 1

    return applied


def mixdown_voice_excluding_strip(scene: bpy.types.Scene, exclude_name: str, out_wav: str) -> str:
    """Temporarily mute the selected BGM strip, mix down remaining voice tracks, then restore mute state."""
    strips = get_vse_strips(scene)
    bgm = strips.get(exclude_name) if exclude_name else None
    prev_mute = bool(bgm.mute) if bgm else False
    try:
        if bgm:
            bgm.mute = True
        return mixdown_timeline_audio(scene, out_wav)
    finally:
        if bgm:
            bgm.mute = prev_mute


def apply_bgm_ducking(
    scene: bpy.types.Scene,
    bgm_strip_name: str,
    intervals: list[Dict[str, float]],
    normal_vol: float = 0.45,
    duck_vol: float = 0.12,
    attack_frames: int = 4,
    release_frames: int = 10,
) -> int:
    """Insert smooth auto-ducking volume keyframes onto the selected BGM SoundStrip."""
    strips = get_vse_strips(scene)
    bgm = strips.get(bgm_strip_name)
    if not bgm or bgm.type != "SOUND":
        raise RuntimeError("未找到选中的 BGM 音频片段。")

    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    f0 = int(scene.frame_start)
    b_start = int(bgm.frame_final_start)
    b_end = int(bgm.frame_final_end)

    bgm.volume = normal_vol
    bgm.keyframe_insert(data_path="volume", frame=b_start)

    count = 0
    for iv in intervals:
        s_f = f0 + int(round(float(iv["start"]) * fps))
        e_f = f0 + int(round(float(iv["end"]) * fps))
        if e_f <= b_start or s_f >= b_end:
            continue

        pre = max(b_start, s_f - attack_frames)
        in_f = max(b_start, s_f)
        out_f = min(b_end, e_f)
        post = min(b_end, e_f + release_frames)

        if pre < in_f:
            bgm.volume = normal_vol
            bgm.keyframe_insert(data_path="volume", frame=pre)
        bgm.volume = duck_vol
        bgm.keyframe_insert(data_path="volume", frame=in_f)
        bgm.volume = duck_vol
        bgm.keyframe_insert(data_path="volume", frame=out_f)
        if post > out_f:
            bgm.volume = normal_vol
            bgm.keyframe_insert(data_path="volume", frame=post)
        count += 1

    return count


SUBTITLE_TEXT_BLOCK = "AI_Subtitles_Edit"


def load_cues_into_text_block(cues_json_path: str) -> str:
    """Load cues.json into an editable Blender Text datablock for Descript-style editing."""
    import json

    data = json.loads(open(cues_json_path, encoding="utf-8").read())
    lines = [
        "# 可直接修改文字或删除不需要的行，完成后在右侧面板点「从修改稿重新渲染字幕」",
        f"# SOURCE: {cues_json_path}",
    ]
    for c in data.get("cues", []):
        lines.append(f"[{c['id']}] {float(c['start']):.3f}-{float(c['end']):.3f} | {c['text']}")

    txt = bpy.data.texts.get(SUBTITLE_TEXT_BLOCK)
    if txt is None:
        txt = bpy.data.texts.new(SUBTITLE_TEXT_BLOCK)
    txt.clear()
    txt.write("\n".join(lines) + "\n")
    return SUBTITLE_TEXT_BLOCK


def save_text_block_to_cues_json(fallback_cues_path: str) -> str:
    """Parse edited lines from Blender Text datablock back into cues JSON."""
    import json
    import re

    txt = bpy.data.texts.get(SUBTITLE_TEXT_BLOCK)
    if txt is None:
        raise RuntimeError(f"未找到字幕编辑文本块「{SUBTITLE_TEXT_BLOCK}」，请先生成一次动态字幕。")

    line_re = re.compile(r"^\s*\[(\d+)\]\s*([0-9.]+)\s*-\s*([0-9.]+)\s*\|\s*(.+?)\s*$")
    source_path = fallback_cues_path
    new_cues = []

    for raw in txt.as_string().splitlines():
        if raw.startswith("# SOURCE:"):
            cand = raw.split(":", 1)[1].strip()
            if cand:
                source_path = cand
            continue
        m = line_re.match(raw)
        if not m:
            continue
        s0 = float(m.group(2))
        s1 = float(m.group(3))
        text = m.group(4).strip()
        if text and s1 > s0:
            new_cues.append(
                {
                    "id": len(new_cues) + 1,
                    "start": round(s0, 3),
                    "end": round(s1, 3),
                    "text": text,
                    "words": [],
                }
            )

    if not new_cues:
        raise RuntimeError("文本块中没有有效的字幕行（格式应为 [1] 1.000-2.500 | 字幕内容）。")
    if not source_path:
        raise RuntimeError("缺少源 cues.json 路径。")

    orig_dur = new_cues[-1]["end"] + 0.5
    if os.path.isfile(source_path):
        try:
            old = json.loads(open(source_path, encoding="utf-8").read())
            orig_dur = float(old.get("duration") or orig_dur)
        except Exception:
            pass

    with open(source_path, "w", encoding="utf-8") as f:
        json.dump({"duration": orig_dur, "cues": new_cues}, f, ensure_ascii=False, indent=2)
    return source_path


def replace_subtitle_overlay_strip(scene: bpy.types.Scene, filepath: str, start_frame: int):
    """Replace existing SUB_Dynamic strip in-place (or add a new one on top)."""
    strips = get_vse_strips(scene)
    target_ch = 0
    for s in list(strips):
        if s.name.startswith("SUB_Dynamic"):
            target_ch = int(s.channel)
            strips.remove(s)
    return add_overlay_strip(
        scene=scene,
        filepath=filepath,
        start_frame=start_frame,
        channel=target_ch,
        name="SUB_Dynamic",
    )


def add_broll_strip_with_ken_burns(
    scene: bpy.types.Scene,
    item: Dict[str, Any],
    base_start_frame: int,
):
    """Add an image or video B-roll strip on an upper free channel with smooth fade & Ken Burns zoom."""
    filepath = item["path"]
    if not os.path.isfile(filepath):
        return None

    strips = get_vse_strips(scene)
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    f_in = max(1, int(base_start_frame) + int(round(float(item["start"]) * fps)))
    dur_f = max(12, int(round(float(item.get("duration", 3.0)) * fps)))
    ch = _find_free_overlay_channel(strips, f_in, min_channel=3)

    if item.get("type") == "IMAGE":
        strip = strips.new_image(
            name=f"BROLL_{os.path.splitext(os.path.basename(filepath))[0][:18]}",
            filepath=filepath,
            channel=ch,
            frame_start=f_in,
        )
        strip.frame_final_duration = dur_f
    else:
        strip = strips.new_movie(
            name=f"BROLL_{os.path.splitext(os.path.basename(filepath))[0][:18]}",
            filepath=filepath,
            channel=ch,
            frame_start=f_in,
        )
        if int(strip.frame_final_duration) > dur_f:
            strip.frame_offset_end = max(0, int(strip.frame_duration) - dur_f)

    strip.blend_type = "ALPHA_OVER"
    f_end = int(strip.frame_final_end)
    fade = min(6, max(2, (f_end - f_in) // 6))

    # Smooth fade in/out
    strip.blend_alpha = 0.0
    strip.keyframe_insert("blend_alpha", frame=f_in)
    strip.blend_alpha = 1.0
    strip.keyframe_insert("blend_alpha", frame=f_in + fade)
    strip.blend_alpha = 1.0
    strip.keyframe_insert("blend_alpha", frame=f_end - fade)
    strip.blend_alpha = 0.0
    strip.keyframe_insert("blend_alpha", frame=f_end)

    # Auto-cover aspect ratio so B-roll never leaves black bars or stretches
    base_scale = fit_strip_to_canvas(scene, strip, mode="COVER")

    # Ken Burns gentle 1.0 -> 1.08 zoom on top of base_scale
    tr = strip.transform
    tr.scale_x = base_scale
    tr.scale_y = base_scale
    tr.keyframe_insert("scale_x", frame=f_in)
    tr.keyframe_insert("scale_y", frame=f_in)
    tr.scale_x = base_scale * 1.08
    tr.scale_y = base_scale * 1.08
    tr.keyframe_insert("scale_x", frame=f_end)
    tr.keyframe_insert("scale_y", frame=f_end)

    return strip


def fit_strip_to_canvas(scene: bpy.types.Scene, strip, mode: str = "COVER") -> float:
    """Scale an IMAGE or MOVIE strip proportionally to COVER (no black bars) or FIT the scene canvas."""
    if strip.type not in ("IMAGE", "MOVIE"):
        return 1.0

    res_x = max(1, int(scene.render.resolution_x))
    res_y = max(1, int(scene.render.resolution_y))
    src_x, src_y = 0, 0

    elems = getattr(strip, "elements", None)
    if elems and len(elems) > 0:
        src_x = int(getattr(elems[0], "orig_width", 0) or 0)
        src_y = int(getattr(elems[0], "orig_height", 0) or 0)

    if src_x <= 0 or src_y <= 0:
        return 1.0

    # Blender VSE defaults to fitting strip into canvas (scale=1.0 corresponds to min(res_x/src_x, res_y/src_y))
    fit_ratio = min(res_x / src_x, res_y / src_y)
    cover_ratio = max(res_x / src_x, res_y / src_y)
    target_scale = (cover_ratio / fit_ratio) if (mode.upper() == "COVER" and fit_ratio > 0) else 1.0
    strip.transform.scale_x = target_scale
    strip.transform.scale_y = target_scale
    return target_scale


def fit_all_visual_strips(scene: bpy.types.Scene, mode: str = "COVER") -> int:
    """Fit all visual strips (except subtitle/Remotion overlays) to canvas without black bars."""
    strips = list(get_vse_strips(scene))
    count = 0
    for s in strips:
        if s.type in ("IMAGE", "MOVIE") and not s.name.startswith("RM_") and not s.name.startswith("SUB_"):
            fit_strip_to_canvas(scene, s, mode=mode)
            count += 1
    return count


def add_tts_audio_strip(scene: bpy.types.Scene, audio_path: str, start_frame: int):
    """Insert a synthesized TTS WAV strip at the playhead on the first free audio channel."""
    if not os.path.isfile(audio_path):
        raise FileNotFoundError(f"TTS audio not found: {audio_path}")
    strips = get_vse_strips(scene)
    f_in = max(1, int(start_frame))
    ch = _find_free_overlay_channel(strips, f_in, min_channel=1)
    strip = strips.new_sound(
        name=f"TTS_{os.path.splitext(os.path.basename(audio_path))[0][:16]}",
        filepath=audio_path,
        channel=ch,
        frame_start=f_in,
    )
    scene.frame_end = max(scene.frame_end, int(strip.frame_final_end))
    return strip


def export_timeline_snapshot(scene: bpy.types.Scene) -> Dict[str, Any]:
    """Build a compact JSON-serializable snapshot of the current VSE timeline for the LLM agent."""
    strips = list(get_vse_strips(scene))
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    f0 = int(scene.frame_start)
    se = scene.sequence_editor
    active = getattr(se, "active_strip", None) if se else None

    items = []
    for s in sorted(strips, key=lambda x: (int(x.channel), int(x.frame_final_start))):
        item = {
            "name": s.name,
            "type": s.type,
            "channel": int(s.channel),
            "start_sec": round((int(s.frame_final_start) - f0) / fps, 3),
            "end_sec": round((int(s.frame_final_end) - f0) / fps, 3),
            "duration_sec": round(int(s.frame_final_duration) / fps, 3),
            "selected": bool(getattr(s, "select", False)),
        }
        if s.type == "SOUND":
            item["volume"] = round(float(getattr(s, "volume", 1.0)), 3)
        items.append(item)

    return {
        "fps": round(fps, 3),
        "width": int(scene.render.resolution_x),
        "height": int(scene.render.resolution_y),
        "frame_start": f0,
        "duration_sec": round(max(0, int(scene.frame_end) - f0 + 1) / fps, 3),
        "playhead_sec": round((int(scene.frame_current) - f0) / fps, 3),
        "active_strip": active.name if active else "",
        "strips": items,
    }


def execute_agent_actions(scene: bpy.types.Scene, actions: list[Dict[str, Any]]) -> int:
    """Execute validated atomic timeline actions with a Blender undo checkpoint (Ctrl+Z supported)."""
    if not actions:
        return 0
    try:
        bpy.ops.ed.undo_push(message="AI 剪辑指令")
    except Exception:
        pass

    strips = get_vse_strips(scene)
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    f0 = int(scene.frame_start)
    se = scene.sequence_editor
    active = getattr(se, "active_strip", None) if se else None

    def _resolve_targets(name_or_kw: str):
        kw = str(name_or_kw or "ACTIVE").strip()
        if kw == "ALL_SOUND":
            return [s for s in list(strips) if s.type == "SOUND"]
        if kw == "ALL_VISUAL":
            return [s for s in list(strips) if s.type in ("IMAGE", "MOVIE") and not s.name.startswith("RM_") and not s.name.startswith("SUB_")]
        if kw == "ACTIVE":
            return [active] if active else [s for s in list(strips) if getattr(s, "select", False)]
        found = strips.get(kw)
        return [found] if found else []

    executed = 0
    for act in actions:
        op = act.get("op", "")
        if op == "delete_strip":
            for s in _resolve_targets(act.get("target", "ACTIVE")):
                strips.remove(s)
                executed += 1
        elif op == "trim_strip":
            ts = max(0.0, float(act.get("trim_start_sec", 0.0)))
            te = max(0.0, float(act.get("trim_end_sec", 0.0)))
            for s in _resolve_targets(act.get("target", "ACTIVE")):
                s.frame_offset_start += int(round(ts * fps))
                s.frame_offset_end += int(round(te * fps))
                executed += 1
        elif op == "move_strip":
            new_start_f = f0 + int(round(float(act.get("start_sec", 0.0)) * fps))
            new_ch = int(act.get("channel", 0))
            for s in _resolve_targets(act.get("target", "ACTIVE")):
                delta = new_start_f - int(s.frame_final_start)
                s.frame_start = int(s.frame_start) + delta
                if new_ch > 0:
                    s.channel = new_ch
                executed += 1
        elif op == "set_volume":
            vol = max(0.0, min(3.0, float(act.get("volume", 1.0))))
            for s in _resolve_targets(act.get("target", "ACTIVE")):
                if s.type == "SOUND":
                    s.volume = vol
                    executed += 1
        elif op == "add_fade":
            fi = max(0.0, float(act.get("fade_in_sec", 0.0)))
            fo = max(0.0, float(act.get("fade_out_sec", 0.0)))
            for s in _resolve_targets(act.get("target", "ACTIVE")):
                fs, fe = int(s.frame_final_start), int(s.frame_final_end)
                prop = "volume" if s.type == "SOUND" else "blend_alpha"
                base_val = float(getattr(s, prop, 1.0))
                if fi > 0:
                    df = max(1, int(round(fi * fps)))
                    setattr(s, prop, 0.0)
                    s.keyframe_insert(data_path=prop, frame=fs)
                    setattr(s, prop, base_val)
                    s.keyframe_insert(data_path=prop, frame=min(fe, fs + df))
                if fo > 0:
                    df = max(1, int(round(fo * fps)))
                    setattr(s, prop, base_val)
                    s.keyframe_insert(data_path=prop, frame=max(fs, fe - df))
                    setattr(s, prop, 0.0)
                    s.keyframe_insert(data_path=prop, frame=fe)
                executed += 1
        elif op == "add_zoom":
            z_cnt = apply_zoom_keyframes(
                scene,
                [{"start": float(act.get("start_sec", 0.0)), "end": float(act.get("end_sec", 2.0)), "scale": float(act.get("scale", 1.12))}],
            )
            executed += max(1, z_cnt)
        elif op == "add_overlay" and act.get("overlay_path"):
            ov_f = f0 + int(round(float(act.get("start_sec", 0.0)) * fps))
            add_overlay_strip(scene, act["overlay_path"], start_frame=ov_f, channel=0, name=f"RM_{act.get('composition', 'Card')}")
            executed += 1
        elif op == "fit_canvas":
            mode = str(act.get("mode", "COVER"))
            for s in _resolve_targets(act.get("target", "ALL_VISUAL")):
                fit_strip_to_canvas(scene, s, mode=mode)
                executed += 1

    all_ends = [int(s.frame_final_end) for s in strips]
    if all_ends:
        scene.frame_end = max(1, max(all_ends) - 1)
    return executed





