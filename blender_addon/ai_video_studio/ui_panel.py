"""Blender 5.0 VSE native menus & progressive-disclosure AI Studio sidebar UI."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    StringProperty,
)

from . import timeline_ops, worker_client

_FONT_ENUM_CACHE: list[tuple[str, str, str]] = []

_FEATURED_FONTS = [
    ("Noto Sans CJK SC", "思源黑体", "现代干净无衬线黑体（百搭）"),
    ("Smiley Sans", "得意黑", "现代斜体标题与科普字幕"),
    ("LXGW WenKai", "霞鹜文楷", "温润手写楷体（知识区/Vlog）"),
    ("LXGW WenKai Medium", "霞鹜文楷 · 中粗", "更清晰的加粗版霞鹜文楷"),
    ("Noto Serif CJK SC", "思源宋体", "电影与人文感衬线体"),
    ("Noto Sans Mono CJK SC", "思源等宽黑体", "科技/代码风等宽字体"),
    ("AR PL UKai CN", "文鼎楷体", "传统楷体"),
    ("AR PL UMing CN", "文鼎明体", "传统宋体/明体"),
]


def _scan_system_zh_fonts(force: bool = False) -> list[tuple[str, str, str]]:
    global _FONT_ENUM_CACHE
    if _FONT_ENUM_CACHE and not force:
        return _FONT_ENUM_CACHE

    installed: set[str] = set()
    try:
        out = subprocess.check_output(
            ["fc-list", ":lang=zh", "family"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        for line in out.splitlines():
            for part in line.split(","):
                name = part.strip()
                if name:
                    installed.add(name)
    except Exception:
        pass

    items: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for fid, label, desc in _FEATURED_FONTS:
        if not installed or fid in installed:
            items.append((fid, label, desc))
            seen.add(fid)

    for name in sorted(installed):
        if name in seen:
            continue
        if any(tag in name for tag in (" HK", " JP", " KR", " TC", " TW")):
            continue
        items.append((name, name, f"系统字体：{name}"))
        seen.add(name)

    items.append(("CUSTOM", "自定义字体...", "手动输入系统已安装的任意字体族名"))
    _FONT_ENUM_CACHE = items
    return _FONT_ENUM_CACHE


def _font_enum_items(self, context):
    return _scan_system_zh_fonts(force=False)


def _get_addon_prefs(context: bpy.types.Context):
    addon_name = __package__.split(".")[0]
    return context.preferences.addons[addon_name].preferences


def _resolve_backend_paths(context: bpy.types.Context) -> tuple[str, str]:
    prefs = _get_addon_prefs(context)
    repo_root = Path(__file__).resolve().parent.parent.parent

    python_bin = prefs.python_executable.strip()
    if not python_bin:
        venv_py = repo_root / ".venv" / "bin" / "python3"
        python_bin = str(venv_py) if venv_py.exists() else (shutil.which("python3") or "python3")

    backend_cli = prefs.backend_cli_path.strip() or str(repo_root / "backend" / "cli.py")
    if not os.path.exists(backend_cli):
        raise FileNotFoundError(f"未找到后台 CLI：{backend_cli}")
    return python_bin, backend_cli


def _rgb_to_hex(color) -> str:
    r, g, b = color
    return "#{:02x}{:02x}{:02x}".format(
        int(max(0, min(255, round(r * 255)))),
        int(max(0, min(255, round(g * 255)))),
        int(max(0, min(255, round(b * 255)))),
    )


class AIVS_SceneProps(bpy.types.PropertyGroup):
    # --- 渐进式披露：折叠开关（默认全部收起，按需展开） ---
    show_audio_opts: BoolProperty(name="高级设置", default=False)
    show_sub_opts: BoolProperty(name="样式与字体", default=False)
    show_visual_opts: BoolProperty(name="画面设置", default=False)
    show_tts_opts: BoolProperty(name="AI 补录配音", default=False)
    show_export_opts: BoolProperty(name="导出设置", default=False)

    # --- 一句话 AI 指令 ---
    agent_prompt: StringProperty(
        name="AI 指令",
        description="输入自然语言直接操控时间线（如：在当前位置加标题卡叫‘开源反超’、给选中片段结尾加1秒淡出），支持 Ctrl+Z 撤销",
        default="",
    )

    # --- 本地 AI 补录配音 (Qwen3-TTS) ---
    tts_text: StringProperty(
        name="补录台词",
        description="输入漏说或需要补录的一句话，用本地 Qwen3-TTS 生成并插入播放头位置",
        default="",
    )
    tts_voice: EnumProperty(
        name="音色",
        items=[
            ("dylan", "Dylan (自然口语男声)", "放松平稳、像老朋友聊天"),
            ("ryan", "Ryan (沉稳男声)", "稳重清晰"),
            ("uncle_fu", "Uncle Fu (磁性低沉男声)", "叙事纪录片质感"),
            ("vivian", "Vivian (清晰女声)", "自然流畅"),
            ("serena", "Serena (温和女声)", "亲和力强"),
        ],
        default="dylan",
    )

    # --- 去气口与音频参数 ---
    ai_pacing: EnumProperty(
        name="节奏",
        description="选择去气口松紧节奏",
        items=[
            ("tight", "紧促", "短视频快节奏（0.20s 切分、0.04s 留白）"),
            ("balanced", "自然", "标准口播节奏（0.30s 切分、0.07s 留白）"),
            ("relaxed", "舒缓", "播客叙事节奏（0.48s 切分、0.11s 留白）"),
            ("custom", "自定义", "手动微调停顿、合并与留白"),
        ],
        default="tight",
    )
    ai_rms_snap: BoolProperty(
        name="波形贴边",
        description="用 10ms 声学能量包络校准切点，防吞字、防留吸气声",
        default=True,
    )
    ai_micro_fade: IntProperty(
        name="防爆音淡化",
        description="音频切点首尾自动微淡入淡出帧数（消除硬切咔哒声）",
        default=1,
        min=0,
        max=5,
    )
    ai_use_llm: BoolProperty(
        name="语义删 NG",
        description="启用本地 Qwen4 审稿删除重录 NG 与口癖，并保留话题呼吸感",
        default=True,
    )
    ai_instruction: StringProperty(
        name="剪辑要求",
        description="自定义大模型删改偏好",
        default="删除口癖、卡壳和重录NG段，保留自然流畅的最终表达",
    )
    ai_min_pause: FloatProperty(name="停顿(秒)", default=0.25, min=0.12, max=2.0)
    ai_merge_gap: FloatProperty(name="合并(秒)", default=0.10, min=0.0, max=1.5)
    padding: FloatProperty(name="留白(秒)", default=0.08, min=0.0, max=1.0)

    denoise_mix: FloatProperty(
        name="降噪强度",
        description="RNNoise 神经网络降噪干湿混合比（0.55~0.75 最自然保真）",
        default=0.65,
        min=0.1,
        max=1.0,
    )
    target_lufs: FloatProperty(name="响度(LUFS)", default=-16.0, min=-30.0, max=-8.0)
    bgm_normal_vol: FloatProperty(name="平时音量", default=0.45, min=0.05, max=1.5)
    bgm_duck_vol: FloatProperty(name="闪避音量", default=0.12, min=0.01, max=0.8)
    noise_db: FloatProperty(name="分贝阈值", default=-35.0, min=-70.0, max=-5.0)
    min_silence: FloatProperty(name="最短静音", default=0.45, min=0.1, max=5.0)

    # --- 字幕参数 ---
    sub_style: EnumProperty(
        name="风格",
        items=[
            ("clean_cinema", "极简影视", "无黑框、柔和投影、克制高亮"),
            ("bili_pop", "科普描边", "无黑框、清晰立体描边与微弹"),
            ("glass_pill", "磨砂胶囊", "极简半透明毛玻璃圆角条"),
        ],
        default="clean_cinema",
    )
    sub_font_preset: EnumProperty(name="字体", items=_font_enum_items)
    sub_font_custom: StringProperty(name="字体名", default="Noto Sans CJK SC")
    sub_font_size: IntProperty(name="字号", default=52, min=24, max=120)
    sub_max_chars: IntProperty(name="单行字数", default=16, min=8, max=30)
    sub_use_llm_fix: BoolProperty(
        name="语义断句与纠错",
        description="由本地 Qwen4 按完整句子断行并修正同音错别字",
        default=True,
    )
    last_cues_json: StringProperty(default="")

    # --- 画面 / B-roll / 动效参数 ---
    broll_dir: StringProperty(name="素材夹", subtype="DIR_PATH", default="")
    broll_max_items: IntProperty(name="配图上限", default=4, min=1, max=12)
    director_max_overlays: IntProperty(name="卡片上限", default=3, min=1, max=8)
    overlay_template: EnumProperty(
        name="模板",
        items=[
            ("TitleCard", "标题卡", "居中极简大标题卡片"),
            ("LowerThird", "注解条", "左下角滑入式注解条"),
            ("PopCaption", "金句花字", "底部大号描边金句"),
        ],
        default="TitleCard",
    )
    overlay_title: StringProperty(name="主标题", default="核心观点")
    overlay_subtitle: StringProperty(name="副标题", default="")
    overlay_color: FloatVectorProperty(
        name="强调色",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.98, 0.75, 0.14),
    )
    overlay_duration: FloatProperty(name="时长(秒)", default=3.0, min=0.5, max=15.0)
    overlay_codec: EnumProperty(
        name="透明编码",
        items=[("vp9", "WebM (轻便)", ""), ("prores", "ProRes (无损)", "")],
        default="vp9",
    )
    overlay_channel: IntProperty(name="轨道", default=0, min=0, max=128)

    # --- 导出参数 ---
    export_mp4_path: StringProperty(name="路径", subtype="FILE_PATH", default="")
    export_workers: IntProperty(name="并发核数", default=4, min=1, max=16)

    # --- 批处理 / Agent 桥接参数 ---
    media_path: StringProperty(name="源素材", subtype="FILE_PATH", default="")
    plan_json_path: StringProperty(name="计划 JSON", subtype="FILE_PATH", default="")
    target_fps: FloatProperty(name="帧率", default=30.0, min=1.0, max=120.0)
    normalize_audio: BoolProperty(name="响度标准化", default=True)
    ingest_before_jumpcut: BoolProperty(name="先转码规范化", default=True)
    clear_existing: BoolProperty(name="清空时间线", default=False)
    start_frame: IntProperty(name="起始帧", default=0, min=0)


# =============================================================================
# Operators（精简名称，细节收进悬停提示）
# =============================================================================


class AIVS_OT_InplaceAIJumpcut(bpy.types.Operator):
    bl_idname = "aivs.inplace_ai_jumpcut"
    bl_label = "去气口"
    bl_description = "用本地 Whisper + Qwen4 + 10ms 波形贴边，就地切除气口、口癖和重录 NG（非破坏性）"

    def execute(self, context: bpy.types.Context):
        target = timeline_ops.find_strip_pair(context.scene)
        if not target:
            self.report({"WARNING"}, "请先在时间线上选中一个视频或音频片段。")
            return {"CANCELLED"}

        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
            prefs = _get_addon_prefs(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        props = context.scene.aivs_props
        fps = context.scene.render.fps / (context.scene.render.fps_base or 1.0)
        cli_args = [
            "ai-jumpcut",
            "--input", target["filepath"],
            "--fps", str(round(fps, 4)),
            "--whisper-model", prefs.whisper_model.strip() or "auto",
            "--pacing", props.ai_pacing,
            "--llm-base-url", prefs.llm_base_url.strip() or "http://127.0.0.1:8080/v1",
            "--llm-model", prefs.llm_model.strip() or "qwen4-35b-a3b-ud-q4_k_xl",
            "--llm-api-key", prefs.llm_api_key.strip() or "local",
            "--instruction", props.ai_instruction.strip(),
        ]
        if props.ai_pacing == "custom":
            cli_args += [
                "--min-pause", str(props.ai_min_pause),
                "--padding", str(props.padding),
                "--merge-gap", str(props.ai_merge_gap),
            ]
        if not props.ai_rms_snap:
            cli_args.append("--no-rms-snap")
        if not props.ai_use_llm:
            cli_args.append("--no-llm")

        scene_name = context.scene.name
        micro_fade = int(props.ai_micro_fade)
        saved_target = {
            "filepath": target["filepath"],
            "movie_name": target["movie_name"],
            "sound_name": target["sound_name"],
        }

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            plan = payload["plan"]
            summary = plan.get("summary", {})
            removed = float(summary.get("removed_duration", 0.0))
            dropped = int(payload.get("dropped_count", 0))
            if int(payload.get("unit_count", 0)) == 0:
                return "未识别到有效人声"
            cnt, _ = timeline_ops.apply_inplace_jumpcut(
                scn, plan, saved_target, micro_fade_frames=micro_fade
            )
            return f"去气口完成：{cnt} 段，删 {removed:.1f}s（NG {dropped} 处）"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "去气口", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_InplaceDenoiseVoice(bpy.types.Operator):
    bl_idname = "aivs.inplace_denoise_voice"
    bl_label = "降噪"
    bl_description = "用本地 RNNoise 神经网络保真降噪 + 响度标准化，就地替换选中音频"

    def execute(self, context: bpy.types.Context):
        target = timeline_ops.find_strip_pair(context.scene)
        if not target or not target.get("sound_name"):
            self.report({"WARNING"}, "请先在轨道上选中带声音的片段。")
            return {"CANCELLED"}

        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        props = context.scene.aivs_props
        cli_args = [
            "denoise-voice",
            "--input", target["filepath"],
            "--denoise-mix", str(round(props.denoise_mix, 2)),
            "--target-lufs", str(props.target_lufs),
        ]
        scene_name = context.scene.name
        saved_target = {"filepath": target["filepath"], "sound_name": target["sound_name"]}

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            timeline_ops.replace_sound_strip_inplace(scn, payload["audio"]["path"], saved_target)
            return "降噪完成"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "人声降噪", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_BGMDucking(bpy.types.Operator):
    bl_idname = "aivs.bgm_ducking"
    bl_label = "闪避 BGM"
    bl_description = "选中背景音乐条，自动检测人声开口并在说话时平滑压低 BGM 音量"

    def execute(self, context: bpy.types.Context):
        import tempfile

        se = context.scene.sequence_editor
        active = getattr(se, "active_strip", None) if se else None
        if not active or active.type != "SOUND":
            self.report({"WARNING"}, "请先在轨道上选中一条 BGM 音频片段。")
            return {"CANCELLED"}

        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        props = scene.aivs_props
        bgm_name = active.name
        tmp_wav = os.path.join(tempfile.gettempdir(), f"aivs_voice_only_{scene.name}.wav")
        try:
            timeline_ops.mixdown_voice_excluding_strip(scene, bgm_name, tmp_wav)
        except Exception as exc:
            self.report({"ERROR"}, f"混出人声失败：{exc}")
            return {"CANCELLED"}

        scene_name = scene.name
        normal_v, duck_v = float(props.bgm_normal_vol), float(props.bgm_duck_vol)

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            cnt = timeline_ops.apply_bgm_ducking(
                scn, bgm_name, payload.get("intervals", []), normal_vol=normal_v, duck_vol=duck_v
            )
            return f"BGM 闪避完成：{cnt} 处避让"

        try:
            worker_client.launch_worker_async(
                python_bin, backend_cli, ["bgm-duck", "--input", tmp_wav], "BGM 闪避", _on_done
            )
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_InplaceLoudnorm(bpy.types.Operator):
    bl_idname = "aivs.inplace_loudnorm"
    bl_label = "响度标准化"
    bl_description = "不降噪、不重编码视频，仅统一选中音频的响度（-16 LUFS）"

    def execute(self, context: bpy.types.Context):
        target = timeline_ops.find_strip_pair(context.scene)
        if not target or not target.get("sound_name"):
            self.report({"WARNING"}, "请先选中带声音的片段。")
            return {"CANCELLED"}
        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        props = context.scene.aivs_props
        cli_args = ["normalize-audio", "--input", target["filepath"], "--target-lufs", str(props.target_lufs)]
        scene_name = context.scene.name
        saved_target = {"filepath": target["filepath"], "sound_name": target["sound_name"]}

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if scn:
                timeline_ops.replace_sound_strip_inplace(scn, payload["audio"]["path"], saved_target)
            return "响度标准化完成"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "响度标准化", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_InplaceJumpcut(bpy.types.Operator):
    bl_idname = "aivs.inplace_jumpcut"
    bl_label = "分贝去静音"
    bl_description = "纯 FFmpeg 音量阈值切静音（极速备选，不调用大模型）"

    def execute(self, context: bpy.types.Context):
        target = timeline_ops.find_strip_pair(context.scene)
        if not target:
            self.report({"WARNING"}, "请先选中一个片段。")
            return {"CANCELLED"}
        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        props = context.scene.aivs_props
        fps = context.scene.render.fps / (context.scene.render.fps_base or 1.0)
        cli_args = [
            "jumpcut", "--input", target["filepath"], "--fps", str(round(fps, 4)),
            "--noise-db", str(props.noise_db), "--min-silence", str(props.min_silence), "--padding", str(props.padding),
        ]
        scene_name = context.scene.name
        saved_target = {"filepath": target["filepath"], "movie_name": target["movie_name"], "sound_name": target["sound_name"]}

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            plan = payload["plan"]
            removed = float(plan.get("summary", {}).get("removed_duration", 0.0))
            if int(plan.get("summary", {}).get("segment_count", 0)) <= 1 and removed < 0.05:
                return f"未检出静音（可调高阈值）"
            cnt, _ = timeline_ops.apply_inplace_jumpcut(scn, plan, saved_target)
            return f"分贝切除完成：{cnt} 段，删 {removed:.1f}s"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "分贝去静音", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_GenerateDynamicSubtitles(bpy.types.Operator):
    bl_idname = "aivs.generate_dynamic_subtitles"
    bl_label = "生成字幕"
    bl_description = "识别当前时间线语音 → Qwen4 完整语义断句与纠错 → Remotion 渲染透明高亮字幕并上轨"

    def execute(self, context: bpy.types.Context):
        import tempfile

        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
            prefs = _get_addon_prefs(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        props = scene.aivs_props
        fps = scene.render.fps / (scene.render.fps_base or 1.0)
        f_start, f_end = int(scene.frame_start), int(scene.frame_end)
        dur_sec = max(1.0, (f_end - f_start + 1) / fps)

        tmp_wav = os.path.join(tempfile.gettempdir(), f"aivs_mixdown_{scene.name}.wav")
        try:
            timeline_ops.mixdown_timeline_audio(scene, tmp_wav)
        except Exception as exc:
            self.report({"ERROR"}, f"混出音频失败：{exc}")
            return {"CANCELLED"}

        font_name = (
            props.sub_font_custom.strip()
            if props.sub_font_preset == "CUSTOM" and props.sub_font_custom.strip()
            else props.sub_font_preset
        )
        cli_args = [
            "generate-subtitles",
            "--input", tmp_wav,
            "--fps", str(round(fps, 3)),
            "--width", str(int(scene.render.resolution_x)),
            "--height", str(int(scene.render.resolution_y)),
            "--duration", str(round(dur_sec, 3)),
            "--style", props.sub_style,
            "--font-family", font_name,
            "--accent-color", _rgb_to_hex(props.overlay_color),
            "--font-size", str(int(props.sub_font_size)),
            "--max-chars", str(int(props.sub_max_chars)),
            "--codec", props.overlay_codec,
            "--whisper-model", prefs.whisper_model.strip() or "auto",
            "--llm-base-url", prefs.llm_base_url.strip() or "http://127.0.0.1:8080/v1",
            "--llm-model", prefs.llm_model.strip() or "qwen4-35b-a3b-ud-q4_k_xl",
            "--llm-api-key", prefs.llm_api_key.strip() or "local",
        ]
        if not props.sub_use_llm_fix:
            cli_args.append("--no-llm")

        scene_name = scene.name

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            sub = payload["subtitles"]
            scn.aivs_props.last_cues_json = sub.get("cues_path", "")
            if sub.get("cues_path"):
                try:
                    timeline_ops.load_cues_into_text_block(sub["cues_path"])
                except Exception:
                    pass
            timeline_ops.replace_subtitle_overlay_strip(scn, sub["overlay_path"], start_frame=f_start)
            return f"字幕完成：{sub['cue_count']} 句"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "生成字幕", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_RerenderSubtitles(bpy.types.Operator):
    bl_idname = "aivs.rerender_subtitles"
    bl_label = "同步修改"
    bl_description = "读取文本编辑器「AI_Subtitles_Edit」中的改字内容，跳过识别极速重渲染字幕"

    def execute(self, context: bpy.types.Context):
        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
            cues_path = timeline_ops.save_text_block_to_cues_json(context.scene.aivs_props.last_cues_json)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        props = scene.aivs_props
        fps = scene.render.fps / (scene.render.fps_base or 1.0)
        f_start = int(scene.frame_start)
        font_name = (
            props.sub_font_custom.strip()
            if props.sub_font_preset == "CUSTOM" and props.sub_font_custom.strip()
            else props.sub_font_preset
        )
        cli_args = [
            "rerender-subtitles",
            "--cues-json", cues_path,
            "--fps", str(round(fps, 3)),
            "--width", str(int(scene.render.resolution_x)),
            "--height", str(int(scene.render.resolution_y)),
            "--style", props.sub_style,
            "--font-family", font_name,
            "--accent-color", _rgb_to_hex(props.overlay_color),
            "--font-size", str(int(props.sub_font_size)),
            "--codec", props.overlay_codec,
        ]
        scene_name = scene.name

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            sub = payload["subtitles"]
            timeline_ops.replace_subtitle_overlay_strip(scn, sub["overlay_path"], start_frame=f_start)
            return f"字幕已更新（{sub['cue_count']} 句）"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "同步字幕", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_MatchBroll(bpy.types.Operator):
    bl_idname = "aivs.match_broll"
    bl_label = "智能配图"
    bl_description = "由 Qwen4 按字幕语义从素材夹自动匹配图片/空镜，带淡入淡出和 Ken Burns 缓慢推拉上轨"

    def execute(self, context: bpy.types.Context):
        import tempfile

        props = context.scene.aivs_props
        broll_folder = bpy.path.abspath(props.broll_dir).strip() if props.broll_dir.strip() else ""
        if not broll_folder or not os.path.isdir(broll_folder):
            props.show_visual_opts = True
            self.report({"WARNING"}, "请先在「画面设置」中选择本地 B-roll 素材夹。")
            return {"CANCELLED"}

        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
            prefs = _get_addon_prefs(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        f_start = int(scene.frame_start)
        tmp_wav = os.path.join(tempfile.gettempdir(), f"aivs_broll_{scene.name}.wav")
        try:
            timeline_ops.mixdown_timeline_audio(scene, tmp_wav)
        except Exception as exc:
            self.report({"ERROR"}, f"混出音频失败：{exc}")
            return {"CANCELLED"}

        cli_args = [
            "match-broll",
            "--input", tmp_wav,
            "--broll-dir", broll_folder,
            "--max-items", str(int(props.broll_max_items)),
            "--whisper-model", prefs.whisper_model.strip() or "auto",
            "--llm-base-url", prefs.llm_base_url.strip() or "http://127.0.0.1:8080/v1",
            "--llm-model", prefs.llm_model.strip() or "qwen4-35b-a3b-ud-q4_k_xl",
            "--llm-api-key", prefs.llm_api_key.strip() or "local",
        ]
        if props.last_cues_json and os.path.isfile(props.last_cues_json):
            cli_args += ["--cues-json", props.last_cues_json]

        scene_name = scene.name

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            added = sum(
                1 for item in payload["broll"].get("placements", [])
                if timeline_ops.add_broll_strip_with_ken_burns(scn, item, base_start_frame=f_start)
            )
            return f"智能配图完成：{added} 个镜头"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "智能配图", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_RunAIDirector(bpy.types.Operator):
    bl_idname = "aivs.run_ai_director"
    bl_label = "自动运镜"
    bl_description = "由 Qwen4 识别重点句，自动给主画面加缓慢推拉放大并叠加标题卡/金句"

    def execute(self, context: bpy.types.Context):
        import tempfile

        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
            prefs = _get_addon_prefs(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        props = scene.aivs_props
        fps = scene.render.fps / (scene.render.fps_base or 1.0)
        f_start = int(scene.frame_start)
        tmp_wav = os.path.join(tempfile.gettempdir(), f"aivs_director_{scene.name}.wav")
        try:
            timeline_ops.mixdown_timeline_audio(scene, tmp_wav)
        except Exception as exc:
            self.report({"ERROR"}, f"混出音频失败：{exc}")
            return {"CANCELLED"}

        cli_args = [
            "director-plan",
            "--input", tmp_wav,
            "--fps", str(round(fps, 3)),
            "--width", str(int(scene.render.resolution_x)),
            "--height", str(int(scene.render.resolution_y)),
            "--codec", props.overlay_codec,
            "--whisper-model", prefs.whisper_model.strip() or "auto",
            "--llm-base-url", prefs.llm_base_url.strip() or "http://127.0.0.1:8080/v1",
            "--llm-model", prefs.llm_model.strip() or "qwen4-35b-a3b-ud-q4_k_xl",
            "--llm-api-key", prefs.llm_api_key.strip() or "local",
            "--max-overlays", str(int(props.director_max_overlays)),
        ]
        scene_name = scene.name

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            d = payload["director"]
            z_cnt = timeline_ops.apply_zoom_keyframes(scn, d.get("zooms", []))
            ov_cnt = 0
            scn_fps = scn.render.fps / (scn.render.fps_base or 1.0)
            for ov in d.get("overlays", []):
                ov_frame = f_start + int(round(float(ov["start"]) * scn_fps))
                timeline_ops.add_overlay_strip(scn, ov["overlay_path"], start_frame=ov_frame, channel=0, name=f"RM_{ov['composition']}")
                ov_cnt += 1
            return f"运镜完成：{z_cnt} 缩放 + {ov_cnt} 卡片"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "自动运镜", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_RenderRemotionOverlay(bpy.types.Operator):
    bl_idname = "aivs.render_remotion_overlay"
    bl_label = "加标题卡"
    bl_description = "在当前播放头上方渲染并叠加一张透明动效卡片"

    def execute(self, context: bpy.types.Context):
        props = context.scene.aivs_props
        title = props.overlay_title.strip()
        if not title:
            self.report({"ERROR"}, "请先输入主标题。")
            return {"CANCELLED"}
        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        fps = scene.render.fps / (scene.render.fps_base or 1.0)
        frame_in, scene_name = scene.frame_current, scene.name
        target_ch, tpl = props.overlay_channel, props.overlay_template
        cli_args = [
            "render-overlay",
            "--composition", tpl,
            "--title", title,
            "--subtitle", props.overlay_subtitle.strip(),
            "--accent-color", _rgb_to_hex(props.overlay_color),
            "--duration", str(props.overlay_duration),
            "--fps", str(round(fps, 3)),
            "--width", str(int(scene.render.resolution_x)),
            "--height", str(int(scene.render.resolution_y)),
            "--codec", props.overlay_codec,
        ]

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if scn:
                timeline_ops.add_overlay_strip(scn, payload["overlay"]["overlay_path"], frame_in, target_ch, f"RM_{tpl}")
            return "卡片已叠加"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "渲染卡片", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_FastExportMP4(bpy.types.Operator):
    bl_idname = "aivs.fast_export_mp4"
    bl_label = "导出 MP4"
    bl_description = "多核并发无头渲染 + FFmpeg 无损合流，一键导出高画质 H.264 MP4"

    def execute(self, context: bpy.types.Context):
        import tempfile
        import time

        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        props = scene.aivs_props
        out_mp4 = bpy.path.abspath(props.export_mp4_path).strip() if props.export_mp4_path.strip() else ""
        if not out_mp4:
            base_dir = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else str(Path.home() / "Videos")
            os.makedirs(base_dir, exist_ok=True)
            out_mp4 = os.path.join(base_dir, f"ai_export_{time.strftime('%Y%m%d_%H%M%S')}.mp4")
            props.export_mp4_path = out_mp4
        elif not out_mp4.lower().endswith(".mp4"):
            out_mp4 += ".mp4"

        snap_blend = os.path.join(tempfile.gettempdir(), f"aivs_export_snap_{int(time.time())}.blend")
        try:
            bpy.ops.wm.save_as_mainfile(filepath=snap_blend, copy=True)
        except Exception as exc:
            self.report({"ERROR"}, f"保存工程快照失败：{exc}")
            return {"CANCELLED"}

        cli_args = [
            "export-mp4",
            "--blend", snap_blend,
            "--output", out_mp4,
            "--frame-start", str(int(scene.frame_start)),
            "--frame-end", str(int(scene.frame_end)),
            "--workers", str(int(props.export_workers)),
            "--blender-bin", bpy.app.binary_path or "blender",
        ]

        def _on_done(payload: dict):
            try:
                if os.path.exists(snap_blend):
                    os.remove(snap_blend)
            except Exception:
                pass
            if not payload.get("ok"):
                return None
            ex = payload["export"]
            return f"导出完成：{os.path.basename(ex['output_mp4'])} ({ex['size_mb']}MB)"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "导出 MP4", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_RunJumpcut(bpy.types.Operator):
    bl_idname = "aivs.run_jumpcut"
    bl_label = "批处理导入"
    bl_description = "从外部文件转码规范化并自动去静音排轨"

    def execute(self, context: bpy.types.Context):
        props = context.scene.aivs_props
        src_path = bpy.path.abspath(props.media_path) if props.media_path.strip() else ""
        if not src_path or not os.path.isfile(src_path):
            self.report({"ERROR"}, "请先选择有效的源素材文件。")
            return {"CANCELLED"}
        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        cli_args = [
            "jumpcut", "--input", src_path, "--fps", str(props.target_fps),
            "--noise-db", str(props.noise_db), "--min-silence", str(props.min_silence), "--padding", str(props.padding),
        ]
        if props.ingest_before_jumpcut:
            cli_args.append("--ingest")
        if props.normalize_audio:
            cli_args.append("--normalize-audio")

        scene_name = context.scene.name
        start_f = props.start_frame if props.start_frame > 0 else context.scene.frame_current
        clear_ex = props.clear_existing

        def _on_done(payload: dict):
            if payload.get("ok"):
                scn = bpy.data.scenes.get(scene_name)
                if scn:
                    timeline_ops.apply_edit_plan(scn, payload["plan"], start_frame=start_f, clear_existing=clear_ex)
            return "批处理完成"

        worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "批处理", _on_done)
        return {"FINISHED"}


class AIVS_OT_ApplyPlanJSON(bpy.types.Operator):
    bl_idname = "aivs.apply_plan_json"
    bl_label = "导入 JSON"
    bl_description = "读取外部 AI Agent 生成的剪辑计划 JSON 并构建时间线"

    def execute(self, context: bpy.types.Context):
        props = context.scene.aivs_props
        plan_path = bpy.path.abspath(props.plan_json_path)
        if not plan_path or not os.path.isfile(plan_path):
            self.report({"ERROR"}, "请选择有效的 JSON 文件。")
            return {"CANCELLED"}
        try:
            data = json.loads(Path(plan_path).read_text(encoding="utf-8"))
            start_f = props.start_frame if props.start_frame > 0 else context.scene.frame_current
            count, _ = timeline_ops.apply_edit_plan(context.scene, data.get("plan", data), start_f, clear_existing=props.clear_existing)
        except Exception as exc:
            self.report({"ERROR"}, f"导入失败：{exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"已导入 {count} 段。")
        return {"FINISHED"}


class AIVS_OT_RefreshFonts(bpy.types.Operator):
    bl_idname = "aivs.refresh_fonts"
    bl_label = "刷新字体"
    bl_description = "刷新字体缓存并重新扫描本机中文字体"

    def execute(self, context: bpy.types.Context):
        try:
            subprocess.run(["fc-cache", "-f"], capture_output=True, timeout=10)
        except Exception:
            pass
        items = _scan_system_zh_fonts(force=True)
        self.report({"INFO"}, f"已刷新，共 {max(0, len(items) - 1)} 款中文字体。")
        return {"FINISHED"}


class AIVS_OT_CancelJob(bpy.types.Operator):
    bl_idname = "aivs.cancel_job"
    bl_label = "取消"

    def execute(self, context: bpy.types.Context):
        worker_client.cancel_current_job()
        return {"FINISHED"}


class AIVS_OT_RunAgentCommand(bpy.types.Operator):
    bl_idname = "aivs.run_agent_command"
    bl_label = "执行指令"
    bl_description = "用本地 Qwen4 解析自然语言指令并操作时间线（支持 Ctrl+Z 撤销）"

    def execute(self, context: bpy.types.Context):
        import tempfile

        props = context.scene.aivs_props
        cmd_text = props.agent_prompt.strip()
        if not cmd_text:
            self.report({"WARNING"}, "请先输入一句剪辑指令。")
            return {"CANCELLED"}

        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
            prefs = _get_addon_prefs(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        snap = timeline_ops.export_timeline_snapshot(scene)
        snap_file = os.path.join(tempfile.gettempdir(), f"aivs_snap_{scene.name}.json")
        Path(snap_file).write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")

        cli_args = [
            "agent-edit",
            "--instruction", cmd_text,
            "--snapshot-file", snap_file,
            "--codec", props.overlay_codec,
            "--llm-base-url", prefs.llm_base_url.strip() or "http://127.0.0.1:8080/v1",
            "--llm-model", prefs.llm_model.strip() or "qwen4-35b-a3b-ud-q4_k_xl",
            "--llm-api-key", prefs.llm_api_key.strip() or "local",
        ]
        scene_name = scene.name

        def _on_done(payload: dict):
            try:
                if os.path.exists(snap_file):
                    os.remove(snap_file)
            except Exception:
                pass
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            ag = payload["agent"]
            cnt = timeline_ops.execute_agent_actions(scn, ag.get("actions", []))
            scn.aivs_props.agent_prompt = ""
            return f"已执行 {cnt} 步：{ag.get('summary', '')[:28]}"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "AI 指令", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_AutoPipeline(bpy.types.Operator):
    bl_idname = "aivs.auto_pipeline"
    bl_label = "一键精剪"
    bl_description = "串联 RNNoise 保真降噪 + Whisper/Qwen4 语义去气口，一步到位完成粗剪与人声洗净"

    def execute(self, context: bpy.types.Context):
        target = timeline_ops.find_strip_pair(context.scene)
        if not target:
            self.report({"WARNING"}, "请先在轨道上选中要处理的视频或音频片段。")
            return {"CANCELLED"}
        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
            prefs = _get_addon_prefs(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        props = context.scene.aivs_props
        fps = context.scene.render.fps / (context.scene.render.fps_base or 1.0)
        pacing = props.ai_pacing if props.ai_pacing in ("tight", "balanced", "relaxed") else "tight"
        cli_args = [
            "auto-pipeline",
            "--input", target["filepath"],
            "--fps", str(round(fps, 4)),
            "--denoise-mix", str(round(props.denoise_mix, 2)),
            "--target-lufs", str(props.target_lufs),
            "--pacing", pacing,
            "--whisper-model", prefs.whisper_model.strip() or "auto",
            "--llm-base-url", prefs.llm_base_url.strip() or "http://127.0.0.1:8080/v1",
            "--llm-model", prefs.llm_model.strip() or "qwen4-35b-a3b-ud-q4_k_xl",
            "--llm-api-key", prefs.llm_api_key.strip() or "local",
            "--instruction", props.ai_instruction.strip(),
        ]
        if not props.ai_use_llm:
            cli_args.append("--no-llm")

        scene_name = context.scene.name
        micro_fade = int(props.ai_micro_fade)
        saved_target = {"filepath": target["filepath"], "movie_name": target["movie_name"], "sound_name": target["sound_name"]}

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            plan = payload["plan"]
            removed = float(plan.get("summary", {}).get("removed_duration", 0.0))
            cnt, _ = timeline_ops.apply_inplace_jumpcut(
                scn,
                plan,
                saved_target,
                micro_fade_frames=micro_fade,
                audio_override_path=payload.get("clean_audio_path", ""),
            )
            return f"一键精剪完成：已降噪并切 {cnt} 段（删 {removed:.1f}s）"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "一键精剪", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AIVS_OT_FitCanvas(bpy.types.Operator):
    bl_idname = "aivs.fit_canvas"
    bl_label = "铺满画幅"
    bl_description = "将时间线所有图片/视频等比铺满当前画幅（消除黑边、防止拉伸变形）"

    def execute(self, context: bpy.types.Context):
        cnt = timeline_ops.fit_all_visual_strips(context.scene, mode="COVER")
        self.report({"INFO"}, f"已等比铺满 {cnt} 个画面片段。")
        return {"FINISHED"}


class AIVS_OT_TTSDub(bpy.types.Operator):
    bl_idname = "aivs.tts_dub"
    bl_label = "生成配音"
    bl_description = "调用本机 Qwen3-TTS (:8189) 生成补录配音并插入当前播放头位置"

    def execute(self, context: bpy.types.Context):
        props = context.scene.aivs_props
        txt = props.tts_text.strip()
        if not txt:
            self.report({"WARNING"}, "请先输入要补录的台词。")
            return {"CANCELLED"}
        try:
            python_bin, backend_cli = _resolve_backend_paths(context)
            prefs = _get_addon_prefs(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        scene = context.scene
        frame_in, scene_name = scene.frame_current, scene.name
        cli_args = [
            "tts-dub",
            "--text", txt,
            "--voice", props.tts_voice,
            "--tts-base-url", prefs.tts_base_url.strip() or "http://127.0.0.1:8189/v1",
        ]

        def _on_done(payload: dict):
            if not payload.get("ok"):
                return None
            scn = bpy.data.scenes.get(scene_name)
            if not scn:
                return None
            dub = payload["dub"]
            timeline_ops.add_tts_audio_strip(scn, dub["audio_path"], start_frame=frame_in)
            scn.aivs_props.tts_text = ""
            return f"补录已插入 ({dub['duration']:.1f}s)"

        try:
            worker_client.launch_worker_async(python_bin, backend_cli, cli_args, "AI 补录配音", _on_done)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


# =============================================================================
# 极简右键菜单 & 顶部条菜单
# =============================================================================


class AIVS_MT_ContextSubmenu(bpy.types.Menu):
    bl_idname = "AIVS_MT_context_submenu"
    bl_label = "AI 剪辑"

    def draw(self, context: bpy.types.Context):
        layout = self.layout
        is_running, _ = worker_client.get_status()
        layout.enabled = not is_running
        layout.operator("aivs.inplace_ai_jumpcut", icon="OUTLINER_OB_LIGHT")
        layout.operator("aivs.inplace_denoise_voice", icon="MOD_SMOOTH")
        layout.operator("aivs.bgm_ducking", icon="SOUND")
        layout.separator()
        layout.operator("aivs.generate_dynamic_subtitles", icon="SYNTAX_ON")
        layout.operator("aivs.match_broll", icon="IMAGE_DATA")
        layout.operator("aivs.run_ai_director", icon="CAMERA_DATA")


def _draw_vse_menu_entry(self, context):
    layout = self.layout
    layout.separator()
    layout.menu("AIVS_MT_context_submenu", icon="EXPERIMENTAL")


# =============================================================================
# 渐进式披露主工作台（默认清爽极简，所有细节参数按需展开）
# =============================================================================


def _disclosure_toggle(layout, props, prop_name: str, label: str) -> bool:
    is_open = bool(getattr(props, prop_name))
    icon = "TRIA_DOWN" if is_open else "TRIA_RIGHT"
    row = layout.row()
    row.prop(props, prop_name, text=label, icon=icon, emboss=False)
    return is_open


class AIVS_PT_WorkbenchPanel(bpy.types.Panel):
    bl_label = "AI 剪辑"
    bl_idname = "AIVS_PT_workbench"
    bl_space_type = "SEQUENCE_EDITOR"
    bl_region_type = "UI"
    bl_category = "AI 剪辑"

    def draw(self, context: bpy.types.Context):
        layout = self.layout
        props = context.scene.aivs_props
        is_running, status_text = worker_client.get_status()
        target = timeline_ops.find_strip_pair(context.scene)

        # 仅在运行中或有明确结果时显示紧凑状态栏
        if is_running or status_text != "就绪":
            sbox = layout.box()
            srow = sbox.row(align=True)
            srow.label(text=status_text, icon="TIME" if is_running else "CHECKMARK")
            if is_running:
                srow.operator("aivs.cancel_job", text="", icon="CANCEL")

        # 0. 一句话 AI 指令栏（极简一行）
        cmd_row = layout.row(align=True)
        cmd_row.enabled = not is_running
        cmd_row.prop(props, "agent_prompt", text="", icon="EXPERIMENTAL")
        cmd_row.operator("aivs.run_agent_command", text="", icon="PLAY")

        # 1. 音频与粗剪
        box1 = layout.box()
        head1 = box1.row()
        head1.label(text="音频与粗剪", icon="SOUND")
        if target:
            head1.label(text=(target["movie_name"] or target["sound_name"])[:14])

        c1 = box1.column(align=True)
        c1.enabled = (not is_running) and (target is not None)
        r_main = c1.row(align=True)
        r_main.scale_y = 1.25
        r_main.operator("aivs.auto_pipeline", icon="AUTO")
        r_main.operator("aivs.inplace_ai_jumpcut", icon="OUTLINER_OB_LIGHT")

        r_sub = c1.row(align=True)
        r_sub.operator("aivs.inplace_denoise_voice", icon="MOD_SMOOTH")
        r_sub.operator("aivs.bgm_ducking", icon="SOUND")

        if _disclosure_toggle(box1, props, "show_audio_opts", "参数设置"):
            opt = box1.column(align=True)
            opt.prop(props, "ai_pacing")
            opt.prop(props, "ai_use_llm")
            if props.ai_use_llm:
                opt.prop(props, "ai_instruction", text="")
            row_f = opt.row(align=True)
            row_f.prop(props, "ai_rms_snap")
            row_f.prop(props, "ai_micro_fade")
            if props.ai_pacing == "custom":
                rc = opt.row(align=True)
                rc.prop(props, "ai_min_pause")
                rc.prop(props, "ai_merge_gap")
                opt.prop(props, "padding")
            opt.separator()
            opt.prop(props, "denoise_mix")
            rb = opt.row(align=True)
            rb.prop(props, "bgm_normal_vol")
            rb.prop(props, "bgm_duck_vol")
            opt.prop(props, "target_lufs")
            opt.separator()
            rf = opt.row(align=True)
            rf.enabled = (not is_running) and (target is not None)
            rf.operator("aivs.inplace_loudnorm", icon="SPEAKER")
            rf.operator("aivs.inplace_jumpcut", icon="SCULPTMODE_HLT")

        # 2. 字幕
        box2 = layout.box()
        box2.label(text="字幕", icon="SYNTAX_ON")
        r2 = box2.row(align=True)
        r2.enabled = not is_running
        r2.scale_y = 1.15
        r2.operator("aivs.generate_dynamic_subtitles", icon="SYNTAX_ON")
        # 渐进式披露：仅当已生成字幕文本块时才显示「同步修改」
        if bpy.data.texts.get(timeline_ops.SUBTITLE_TEXT_BLOCK):
            r2.operator("aivs.rerender_subtitles", icon="FILE_REFRESH")

        if _disclosure_toggle(box2, props, "show_sub_opts", "样式与字体"):
            sc = box2.column(align=True)
            sc.prop(props, "sub_style")
            frow = sc.row(align=True)
            frow.prop(props, "sub_font_preset")
            frow.operator("aivs.refresh_fonts", text="", icon="FILE_REFRESH")
            if props.sub_font_preset == "CUSTOM":
                sc.prop(props, "sub_font_custom")
            sc.prop(props, "overlay_color", text="高亮色")
            sr = sc.row(align=True)
            sr.prop(props, "sub_font_size")
            sr.prop(props, "sub_max_chars")
            sc.prop(props, "sub_use_llm_fix")

        # 3. 画面
        box3 = layout.box()
        box3.label(text="画面", icon="IMAGE_DATA")
        r3 = box3.row(align=True)
        r3.enabled = not is_running
        r3.scale_y = 1.15
        r3.operator("aivs.match_broll", icon="IMAGE_DATA")
        r3.operator("aivs.run_ai_director", icon="CAMERA_DATA")

        if _disclosure_toggle(box3, props, "show_visual_opts", "配图与卡片设置"):
            vc = box3.column(align=True)
            vc.prop(props, "broll_dir")
            vr = vc.row(align=True)
            vr.prop(props, "broll_max_items")
            vr.prop(props, "director_max_overlays")
            vc.operator("aivs.fit_canvas", icon="FULLSCREEN_ENTER")
            vc.separator()
            vc.label(text="手动加卡片：")
            vc.prop(props, "overlay_template")
            vc.prop(props, "overlay_title")
            vc.prop(props, "overlay_subtitle")
            vr2 = vc.row(align=True)
            vr2.prop(props, "overlay_duration")
            vr2.prop(props, "overlay_channel")
            vc.prop(props, "overlay_codec")
            vb = vc.row()
            vb.enabled = not is_running
            vb.operator("aivs.render_remotion_overlay", icon="RENDER_ANIMATION")

        # 4. 补录配音（默认折叠）
        if _disclosure_toggle(layout, props, "show_tts_opts", "AI 补录配音"):
            tbox = layout.box()
            tc = tbox.column(align=True)
            tc.prop(props, "tts_text", text="")
            tr = tc.row(align=True)
            tr.prop(props, "tts_voice", text="")
            tr.enabled = not is_running
            tr.operator("aivs.tts_dub", icon="PLAY_SOUND")

        # 5. 导出
        box4 = layout.box()
        r4 = box4.row()
        r4.enabled = not is_running
        r4.scale_y = 1.25
        r4.operator("aivs.fast_export_mp4", icon="EXPORT")
        if _disclosure_toggle(box4, props, "show_export_opts", "导出设置"):
            ec = box4.column(align=True)
            ec.prop(props, "export_mp4_path")
            ec.prop(props, "export_workers")


class AIVS_PT_AutoBatchPanel(bpy.types.Panel):
    bl_label = "批处理 / Agent"
    bl_idname = "AIVS_PT_auto_batch"
    bl_space_type = "SEQUENCE_EDITOR"
    bl_region_type = "UI"
    bl_category = "AI 剪辑"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context: bpy.types.Context):
        layout = self.layout
        props = context.scene.aivs_props
        is_running, _ = worker_client.get_status()

        col = layout.column(align=True)
        col.prop(props, "media_path")
        col.prop(props, "target_fps")
        col.prop(props, "clear_existing")
        b1 = col.row()
        b1.enabled = not is_running
        b1.operator("aivs.run_jumpcut", icon="AUTO")

        layout.separator()
        col2 = layout.column(align=True)
        col2.prop(props, "plan_json_path")
        col2.operator("aivs.apply_plan_json", icon="PLAY")


CLASSES = (
    AIVS_SceneProps,
    AIVS_OT_InplaceAIJumpcut,
    AIVS_OT_InplaceDenoiseVoice,
    AIVS_OT_BGMDucking,
    AIVS_OT_InplaceJumpcut,
    AIVS_OT_InplaceLoudnorm,
    AIVS_OT_GenerateDynamicSubtitles,
    AIVS_OT_RerenderSubtitles,
    AIVS_OT_MatchBroll,
    AIVS_OT_RunAIDirector,
    AIVS_OT_RenderRemotionOverlay,
    AIVS_OT_FastExportMP4,
    AIVS_OT_RunJumpcut,
    AIVS_OT_ApplyPlanJSON,
    AIVS_OT_RefreshFonts,
    AIVS_OT_CancelJob,
    AIVS_OT_RunAgentCommand,
    AIVS_OT_AutoPipeline,
    AIVS_OT_FitCanvas,
    AIVS_OT_TTSDub,
    AIVS_MT_ContextSubmenu,
    AIVS_PT_WorkbenchPanel,
    AIVS_PT_AutoBatchPanel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.aivs_props = bpy.props.PointerProperty(type=AIVS_SceneProps)
    bpy.types.SEQUENCER_MT_context_menu.append(_draw_vse_menu_entry)
    bpy.types.SEQUENCER_MT_strip.append(_draw_vse_menu_entry)


def unregister():
    bpy.types.SEQUENCER_MT_strip.remove(_draw_vse_menu_entry)
    bpy.types.SEQUENCER_MT_context_menu.remove(_draw_vse_menu_entry)
    if hasattr(bpy.types.Scene, "aivs_props"):
        del bpy.types.Scene.aivs_props
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
