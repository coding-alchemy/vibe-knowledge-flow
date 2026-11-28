# Vibe Knowledge Flow

将本地 Markdown 和图片制作成可追溯、可修改的中文知识短片。内容、脚本、视觉、语音、BGM 和视频制作可以按需独立使用，再由工作流组合进 `film.json`，生成可审阅、可独立重渲的成片。

- [项目实现](docs/implementation.md)：能力编排、模块边界、数据契约、制作、审阅与便携交付。
- [使用入口](docs/usage.md)：安装及按任务选择能力。
- [旁白说明](skills/vibe-speech/SKILL.md)与[背景音乐说明](skills/vibe-music/SKILL.md)：配置、音频准备、时间证据、选曲和混音操作。
- [创作 Skill](skills/vibe-knowledge-flow/SKILL.md)：Agent 的创作与作品验收规则。
- [审阅证据](docs/implementation.md#acceptance)：区分内容核对、阶段理解、实际看听与交付验证的覆盖范围。
- [验证记录](docs/validation/execution-report.md)：各阶段实际执行结果及适用范围。

## 快速开始

1. 按[环境安装说明](docs/usage.md#安装与工程目录)准备锁定工具链。
2. 从仓库根目录运行 [6 秒静音示例](skills/vibe-knowledge-flow/references/quickstart.md)，用合成资料创建工程并生成 MP4。
3. 用 Agent 制作自己的作品时，从[在 Agent 中开始](docs/usage.md#在-agent-中开始)进入创作工作流。

有声制作使用旁白候选与可验证的时间证据。背景音乐可独立使用，也可加入短片的最终音轨。SFX 继续延期。已有静音 v1 工程可按使用文档迁移到新目录。真实内容工程及生成媒体保存在 Git 忽略的 `projects/` 或仓库外，请单独备份。

## 许可证

Copyright 2026 Vibe Knowledge Flow contributors.

本项目编写的代码、Skill、文档与示例预设采用 [Apache-2.0](LICENSE)。随仓库分发的第三方材料各有许可，字体来源与许可见[字体声明](assets/fonts/sources.json)。作品、素材和生成音频按其各自的授权使用。
