---
name: vibe-speech
description: 为定稿口播选声、合成或核听旁白，导入录音、对齐短语或将候选绑定到 Film。可独立交付语音。
---

# 语音制作

按交付目标选择入口。真实服务可能发送口播并计费，生成和重试沿用当前会话已明确授权的范围。

- 选择或保存音色时，读[本地语音库](references/preparation.md#本地语音库)。只核听指定录音时，直接按[试听与交付](references/preparation.md#试听与交付)检查原声。
- 独立合成、导入或对齐时，读[在普通目录准备语音](references/preparation.md#在普通目录准备语音)。跨目录复制候选时读[迁移候选](references/preparation.md#迁移候选)。
- 为 Film 的 `speech` 段准备或绑定旁白时，读[影片旁白采用](references/film.md)，按候选所在目录选择绑定命令。

需要生成或调用对齐器时读[命令配置](references/configuration.md)。独立 WAV 在 `audioReady` 后可交付，要求对齐时还须 `timingReady`。实际试听与技术诊断分别报告。
