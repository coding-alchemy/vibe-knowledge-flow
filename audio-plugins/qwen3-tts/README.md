# Qwen3-TTS 命令 Adapter

使用标准库调用百炼非实时 `qwen3-tts-flash` 和 `qwen-audio-3.1-tts-flash`。准备 Python 3.12 后，在本目录运行 `uv sync --locked`，从宿主配置将命令指定为 `["/path/to/.venv/bin/python", "-m", "vkf_qwen3_adapter"]`，工作目录设为本目录的 `src/`。也可直接使用同版本 Python 解释器。宿主在末尾追加请求 JSON 的绝对路径。

显式配置账号对应的地域端点。宿主从 `~/.config/vibe_config/config` 的 `credentials.DASHSCOPE_API_KEY` 读取密钥，仅注入本适配器子进程；[配置方法](../../skills/vibe-speech/references/configuration.md#配置语音命令)不要求向模型提供密钥。适配器仍使用环境变量接口，接收 `zh-CN`、一个音色和至多 600 个 Unicode 字符。一次只提交一次合成请求。下载失败只会重新取同一个音频链接，返回结果中省略该链接和密钥。时间戳能力为 `none`，非流式生成的音频继续使用独立对齐。

`qwen3-tts-flash` 使用空 `providerOptions`。`qwen-audio-3.1-tts-flash` 接受可选的非空字符串 `providerOptions.instruction`，请求 WAV、24 kHz。配置沿用旧的 `/api/v1/services/aigc/multimodal-generation/generation` 时，新模型会在同一主机改用 `/api/v1/services/audio/tts/SpeechSynthesizer`；也可直接配置后一个地址。旧模型继续使用原配置地址。音色与模型须匹配，预设和独立生成示例见[语音准备](../../skills/vibe-speech/references/preparation.md#语音预设与独立合成)。结果保留可取得的请求 ID、字符数及输入/输出 Token 用量。

[百炼接口说明](https://help.aliyun.com/zh/model-studio/qwen-tts-api)

[Qwen-Audio-TTS 非实时接口](https://help.aliyun.com/zh/model-studio/qwen-audio-tts-http-api)

## 普通话示例预设

四份示例使用 `qwen-audio-3.1-tts-flash` 的北京地域系统音色，均要求逐字朗读和不加儿化音。用同一份[示例口播](examples/request.json)比较语气。音色及地域支持见[百炼官方音色列表](https://help.aliyun.com/zh/model-studio/qwen-audio-tts-voice-list)。

| 预设 | 方向 |
| --- | --- |
| [女声 · 自然交流](examples/female-conversational.json) | 明快，适合日常话题 |
| [女声 · 清晰讲解](examples/female-explainer.json) | 从容干练，适合说明因果 |
| [男声 · 利落讲解](examples/male-clear.json) | 清爽平稳，适合概念说明 |
| [男声 · 口语叙述](examples/male-conversational.json) | 平实亲近，适合分享经验 |

### 生成音频试听

按[配置说明](../../skills/vibe-speech/references/configuration.md)设置华北2（北京）的端点和同地域的 API Key。业务空间专属端点的格式为 `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer`，将 `{WorkspaceId}` 换成北京地域的业务空间 ID。端点要求见[百炼非实时接口](https://help.aliyun.com/zh/model-studio/qwen-audio-tts-http-api)。

从仓库根目录运行示例。替换 `--preset` 的文件名即可生成其他样音。每次生成会向百炼发送示例稿且可能计费，音频保存在 Git 忽略的任务目录。

```sh
uv run --locked --no-sync vkf speech prepare projects/voice-demo \
  --request audio-plugins/qwen3-tts/examples/request.json \
  --preset audio-plugins/qwen3-tts/examples/female-conversational.json
```

按照[试听与交付](../../skills/vibe-speech/references/preparation.md#试听与交付)用命令返回的 `candidateId` 找到生成的 WAV。
