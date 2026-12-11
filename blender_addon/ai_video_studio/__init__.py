"""AI Video Studio - Thin Blender 5.0+ VSE Add-on."""

from __future__ import annotations

import importlib

if "bpy" in locals():
    from . import timeline_ops, worker_client, ui_panel
    importlib.reload(timeline_ops)
    importlib.reload(worker_client)
    importlib.reload(ui_panel)
else:
    from . import ui_panel

import bpy
from bpy.props import StringProperty

bl_info = {
    "name": "AI 视频剪辑工作台 (AI Video Studio)",
    "author": "AI Video Studio",
    "version": (0, 1, 0),
    "blender": (5, 0, 0),
    "location": "视频序列编辑器 > 侧边栏 (N) > AI 剪辑",
    "description": "前后端分离的 Blender VSE AI 剪辑工作台（规范导入、自动去气口、Agent 剪辑计划桥接）",
    "category": "Sequencer",
}


class AIVS_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __name__

    python_executable: StringProperty(
        name="外部 Python 路径",
        description="外部独立 Python 解释器路径（留空则自动检测系统 python3）",
        subtype="FILE_PATH",
        default="",
    )
    backend_cli_path: StringProperty(
        name="后台 CLI 路径",
        description="backend/cli.py 路径（留空则自动按项目目录定位）",
        subtype="FILE_PATH",
        default="",
    )
    llm_base_url: StringProperty(
        name="大模型 API 地址",
        description="OpenAI 兼容接口地址（默认连接本机 Qwen4-35B-A3B）",
        default="http://127.0.0.1:8080/v1",
    )
    llm_model: StringProperty(
        name="大模型名称",
        description="用于语义去气口/去 NG 的模型名",
        default="qwen4-35b-a3b-ud-q4_k_xl",
    )
    llm_api_key: StringProperty(
        name="API Key",
        description="本地模型填 local 即可；若切换云端接口可填真实 Key",
        subtype="PASSWORD",
        default="local",
    )
    whisper_model: StringProperty(
        name="Whisper 模型",
        description="auto 将自动复用本地缓存的 faster-whisper-large-v3-turbo",
        default="auto",
    )
    tts_base_url: StringProperty(
        name="本地 TTS 地址",
        description="Qwen3-TTS OpenAI 兼容服务地址（默认 http://127.0.0.1:8189/v1）",
        default="http://127.0.0.1:8189/v1",
    )

    def draw(self, context):
        layout = self.layout
        layout.label(text="外部后台工作站配置（与 Blender 内置 Python 解耦）：")
        layout.prop(self, "python_executable")
        layout.prop(self, "backend_cli_path")
        layout.separator()
        layout.label(text="本地大模型与语音配置：")
        layout.prop(self, "llm_base_url")
        layout.prop(self, "llm_model")
        layout.prop(self, "llm_api_key")
        layout.prop(self, "whisper_model")
        layout.prop(self, "tts_base_url")


def register():
    bpy.utils.register_class(AIVS_AddonPreferences)
    ui_panel.register()


def unregister():
    ui_panel.unregister()
    bpy.utils.unregister_class(AIVS_AddonPreferences)
