# Vibe Knowledge Flow 使用入口

从仓库根目录准备共用环境，再打开对应能力的操作说明。已有有效 Film 可直接构建；制作新片或采用已有稿件时，从工程工作流开始。

## 安装与工程目录

准备 uv、[`.python-version`](../.python-version) 指定的 Python、[`.node-version`](../.node-version) 指定的 Node.js 和 [`package.json`](../package.json) 指定的 npm。在仓库根目录安装锁定依赖。来源捕获、文本校验和普通状态查询只需 Python 环境；完整视频制作需要 Node、Chromium 与媒体工具。

```sh
uv sync --locked
npm ci
npm exec -- playwright install chromium
```

安装 FFmpeg 和 FFprobe。制作 MP4 所用的 FFmpeg 须提供 `libx264` 和 `aac` 编码器，可运行 `ffmpeg -hide_banner -encoders` 确认。工具先查环境变量和 PATH，然后尝试 Homebrew 的 `/opt/homebrew/bin/`。可以显式指定可执行文件。构建清单记录实际工具链，恢复与便携重渲需准备匹配版本和平台。

```sh
export FFMPEG_PATH="$(command -v ffmpeg)"
export FFPROBE_PATH="$(command -v ffprobe)"
```

完整制作链路的验证平台见[执行报告](validation/execution-report.md)。[MLX 本地对齐](../audio-plugins/alignment/README.md)需要搭载 Apple 芯片的 Mac，并有独立的安装步骤。

内容工程放在 Git 忽略的 `projects/<name>/` 或仓库外。资料、来源快照、Film、构建、审阅和导出包单独备份。各操作说明注明命令工作目录。

## 在 Agent 中开始

克隆仓库后，从仓库根目录打开 Agent，保留仓库目录结构，让入口可以找到相邻 Skill、引用文档和 CLI。首次使用可直接发送这条指令：

> 请读取 `skills/vibe-knowledge-flow/SKILL.md`，按其中的静音工程示例制作 6 秒样片，并给出视频路径和构建 ID。

有自己的书时，给 Agent 书稿路径和目标观众即可。已经有问题或指定章节时也可注明。选题和全书概括的区别见[内容选题规则](../skills/vibe-content/references/sources-and-analysis.md#选择主张与解释依据)。只需要一项能力时，指向下表对应的 Skill。

## 选择任务

| 任务 | 操作说明 |
| --- | --- |
| 只分析资料 | [来源捕获与内容分析](../skills/vibe-content/SKILL.md) |
| 写解释、做分镜或生成观众稿 | [解释与分镜](../skills/vibe-script/SKILL.md) |
| 只交付图形、绘图或带时序的视觉结果 | [视觉表达](../skills/vibe-visual/SKILL.md) |
| 生成旁白、导入已有录音或对齐 | [语音准备](../skills/vibe-speech/SKILL.md) |
| 建立或复用本地语音库 | [本地语音库](../skills/vibe-speech/references/preparation.md#本地语音库) |
| 用四套普通话旁白预设自行合成试听（可能计费） | [Qwen 示例预设](../audio-plugins/qwen3-tts/README.md#普通话示例预设) |
| 推荐音乐、导入曲目或生成独立音乐床 | [背景音乐](../skills/vibe-music/SKILL.md) |
| 从有效 Film 构建、预览、审阅或导出 | [视频制作](../skills/vibe-video/SKILL.md) |
| 接入创作结果、保存 Film 或迁移静音 v1 工程 | [工程采用](../skills/vibe-knowledge-flow/references/project.md) |
| 从零运行 6 秒静音示例 | [静音工程示例](../skills/vibe-knowledge-flow/references/quickstart.md) |

接口与行为见[核心实现](implementation.md)。历史执行结果及技术验证命令见[执行报告](validation/execution-report.md)。
