# blender-ai-cut

**面向长期自用的纯本地 AI 视频剪辑工作台（基于 Blender 5.0+ VSE + 本地大模型 + Remotion）。**

前后端完全解耦：
- **Blender 插件（薄壳 UI）**：零第三方重型依赖、异步非阻塞不卡界面、渐进式披露极简设计、无缝集成 VSE 轨道右键菜单与侧边栏。
- **外部后台工作站（Python + FFmpeg + Remotion）**：本地 `faster-whisper` + 本地 OpenAI 兼容大模型（如 `Qwen4-35B-A3B`）+ `RNNoise` 神经网络人声降噪 + `Remotion` 透明动效渲染 + 多核并发无头导出。

## 核心功能

- **声音与粗剪**
  - **一键精剪**：串联 RNNoise 保真降噪 + Whisper/LLM 语义去气口。
  - **AI 语义去气口**：本地 `faster-whisper-large-v3-turbo` 字级时间戳 + 本地 LLM 删 NG 重录/口癖/标记话题呼吸 + 10ms 声学 RMS 波形劈气口与贴边 + 切点微淡入淡出防爆音。
  - **RNNoise 神经网络降噪**：带干湿混合比，洗净底噪同时保留人声质感与空气感。
  - **BGM 自动人声闪避（Auto-Ducking）**：自动检测人声开口区间，平滑压低/抬起 BGM 音量。
  - **本地 AI 补录配音**：对接本地 OpenAI 兼容 TTS 服务（如 Qwen3-TTS）快速补录台词插入播放头。
- **字幕与视觉**
  - **动态高亮字幕**：Whisper 识别 → 本地 LLM 按完整语义断句并纠错 → Remotion 渲染透明逐词高亮字幕（3 套审美预设 + 自动扫描本机中文字体 + 内置文本块 `AI_Subtitles_Edit` 改字秒重渲染）。
  - **AI 智能配图（B-roll）**：按字幕语义匹配本地图片/空镜，自动等比铺满画幅（防黑边）+ 淡入淡出 + Ken Burns 缓慢推拉运镜。
  - **AI 视觉导演**：自动给重点句加平滑推拉缩放关键帧，并批量叠加透明标题卡/注解条/金句花字。
- **AI 交互与出片**
  - **一句话指挥剪辑**：自然语言直接操控时间线（裁切、移动、调音量、淡入淡出、缩放、插卡片、铺满画幅），支持 `Ctrl+Z` 撤销。
  - **一键多核并发导出 MP4**：按帧切片并发拉起多个无头 Blender 渲染 + FFmpeg 无损合流 `H.264 + AAC`。

## 目录结构

```text
blender-ai-cut/
├── backend/
│   ├── cli.py              # 统一后台 CLI 入口
│   ├── media_ops.py        # FFmpeg 探测、规范化、RNNoise 降噪、BGM 人声检测
│   ├── ai_jumpcut.py       # Whisper + 本地 LLM + 10ms RMS 波形贴边语义去气口
│   ├── subtitle_ops.py     # LLM 语义断句/纠错 + Remotion 动态高亮字幕
│   ├── remotion_ops.py     # Remotion 透明动效卡片渲染封装
│   ├── director_ops.py     # AI 视觉导演（自动缩放 + 动效卡片规划）
│   ├── broll_ops.py        # 本地 B-roll 智能匹配
│   ├── agent_ops.py        # 自然语言时间线操作 Agent
│   ├── tts_ops.py          # 本地 OpenAI 兼容 TTS 补录客户端
│   ├── render_ops.py       # 多核并发无头 Blender MP4 导出
│   └── models/
│       └── rnnoise_bd.rnnn # 开源 RNNoise 播客人声降噪模型
├── remotion_overlays/      # Remotion React + TypeScript 透明动效与字幕模板库
├── blender_addon/
│   └── ai_video_studio/    # Blender 5.0+ VSE 轻量中文插件
└── tests/                  # 无头端到端自动化测试脚本
```

## 快速安装

1. **安装后台依赖（独立 `.venv`，不污染 Blender）**：
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install faster-whisper
   cd remotion_overlays && npm install
   ```
2. **链接插件到 Blender 5.0**：
   ```bash
   ln -sfn "$(pwd)/blender_addon/ai_video_studio" ~/.config/blender/5.0/scripts/addons/ai_video_studio
   ```
3. 打开 **Blender 5.0+** → 偏好设置 → 插件 → 启用 **AI 视频剪辑工作台**，进入「视频剪辑」工作区右侧 `N` 面板即可使用。
