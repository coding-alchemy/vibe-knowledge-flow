# 独立创作结果校验与交付

这个文件适用于内容、解释、分镜和视觉结果。按[草稿类型](../../../src/vkf/authoring/models.py)编写任务根下的 `result.json`，使用该格式的 `schemaVersion: 1`。以结果文件所在目录为任务根。各 `inputs` 项必须以相同路径及哈希登记在 `files`，交付时保留这些相对路径与字节。需要外部 typed 记录时，用同时登记于 `inputs` 和 `files` 的 `context.recordsRef` 引入；它只读取显式定义的记录。引用固定来源时带上其文件闭包。

从[已准备 Python 锁定依赖的仓库根目录](../../../docs/usage.md#安装与工程目录)运行以下命令。`task` 指向结果文件所在目录。

```sh
uv run --locked --no-sync vkf authoring validate "$task/result.json"
uv run --locked --no-sync vkf authoring export "$task/result.json" --output "$task/views"
```

[validate_authoring](../../../src/vkf/authoring/validate.py) 返回格式、哈希及引用诊断。按诊断修复当前结果和文件清单后复查，交付结果 JSON、依赖和可读 `working.md`。校验通过后仍按该能力核对来源和表达。解释和分镜的观众稿使用[脚本入口](../../vibe-script/references/script.md#观众稿导出)。
