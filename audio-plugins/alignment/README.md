# MLX 强制对齐 Adapter

适用于 Apple Silicon，使用锁定的 Python 3.12 和 MLX Audio 0.6.5。此独立环境不安装到 VKF 主环境。运行：

```sh
uv sync --locked
.venv/bin/python - <<'PY'
from huggingface_hub import snapshot_download
print(snapshot_download(
    "mlx-community/Qwen3-ForcedAligner-0.6B-8bit",
    revision="0e1a68e91d815300c7c9754b2a7639378b23db15",
    allow_patterns=["*.json", "*.txt", "*.safetensors"],
))
PY
```

把返回的绝对快照目录用作对齐器 `endpoint`。命令为 `["/absolute/alignment/.venv/bin/python", "-m", "vkf_align_adapter"]`，`cwd` 为本目录的 `src/`，`credentialEnv` 为空。首次运行的超时建议至少 180 秒。推理只读固定本地快照并关闭模型联网。

输入是规范化音频、确切口播和短语码点跨度。输出以秒给出短语区间。按原文顺序逐个匹配模型的非标点词元，跨短语、漏字或没有非空区间会拒绝。保留模型的逐词元原始结果，包括零时长词元，供人工核查。使用见 [旁白说明](../../skills/vibe-speech/references/configuration.md#本地对齐)。

[MLX 实现说明](https://github.com/Neywa-Labs/mlx-audio/blob/main/mlx_audio/stt/models/qwen3_asr/README.md) · [固定模型版本](https://huggingface.co/mlx-community/Qwen3-ForcedAligner-0.6B-8bit/tree/0e1a68e91d815300c7c9754b2a7639378b23db15)
