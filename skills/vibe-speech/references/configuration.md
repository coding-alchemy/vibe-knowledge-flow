# 语音命令配置

从[已安装 Python 锁定依赖的仓库根目录](../../../docs/usage.md#安装与工程目录)运行宿主命令。已有 WAV 的离线导入和候选状态查询无需配置。需要生成或本地对齐时，选择相应命令和独立 Adapter 环境。

## 配置语音命令

在 [Qwen Adapter](../../../audio-plugins/qwen3-tts/README.md) 目录安装其独立锁定环境。统一配置文件为 `~/.config/vibe_config/config`（JSON）。用以下命令建立空模板，文件权限为 `0600`、新建目录为 `0700`；已有文件不会被覆盖。

```sh
uv run --locked --no-sync vkf audio config init
```

在本地编辑器中填写配置，**不要把 API Key 发给模型或贴进命令行**。下例仅展示结构：替换命令路径和账号地域端点，在本地填写空字符串中的密钥。模型排查配置时只运行 `audio providers` 查看缺失项，不读取或回显配置原文，不打印环境变量值。真实调用仍遵循 [AGENTS.md](../../../AGENTS.md) 的授权要求。

```json
{
  "audio": {"adapters": [{
    "providerId": "qwen3-api",
    "command": ["/absolute/qwen3-tts/.venv/bin/python", "-m", "vkf_qwen3_adapter"],
    "cwd": "/absolute/qwen3-tts/src",
    "timeoutSeconds": 130,
    "credentialEnv": ["DASHSCOPE_API_KEY"],
    "endpoint": "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
  }],
  "aligners": []},
  "credentials": {"DASHSCOPE_API_KEY": ""}
}
```

运行时由[配置解析模块](../../../src/vkf/audio/config.py)读取文件：`audio` 存命令配置，`credentials` 存“环境变量名 → 密钥值”。启动插件时只提取其 `credentialEnv` 列出的项，注入该子进程；不修改全局环境，不写入请求、候选、日志或交付包。文件中的同名项优先；空值视为未配置，字段不存在时兼容已有环境变量。修改密钥后下次调用生效。

`--config` 可指定其他文件；显式指定的旧格式 `{adapters, aligners}` 仍可用，但不会自动回退旧目录。格式或读取错误仅返回脱敏诊断。`audio providers` 只核对命令、目录和凭据是否存在，不显示值或调用云服务。账号音色、地域及服务能力由实际请求验证；Qwen 当前按无时间证据接入。[百炼接口](https://help.aliyun.com/zh/model-studio/qwen-tts-api)

### 本地对齐

Apple Silicon 可使用 [MLX 对齐 Adapter](../../../audio-plugins/alignment/README.md)。安装锁定环境并下载固定快照后，将一项加入统一配置的 `audio.aligners` 数组：

```json
{
  "providerId": "mlx-qwen3",
  "command": ["/absolute/alignment/.venv/bin/python", "-m", "vkf_align_adapter"],
  "cwd": "/absolute/alignment/src",
  "timeoutSeconds": 180,
  "credentialEnv": [],
  "endpoint": "/absolute/model/snapshots/0e1a68e91d815300c7c9754b2a7639378b23db15"
}
```

生成或导入时加 `--aligner mlx-qwen3`。模型在本机运行，保留原始词元结果和经校验的短语范围。跨短语、漏字、重叠或越界时，候选继续可试听，状态保持 `needs-alignment`。
