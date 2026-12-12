# 独立创作结果校验与交付

内容、解释、分镜和视觉结果按[草稿类型](../../../src/vkf/authoring/models.py)编写 `result.json`，使用 `schemaVersion: 1` 和对应的 `stage`。以结果文件所在目录为任务根。各 `inputs` 项以相同路径及哈希登记在 `files`，交付时保留相对路径与字节。

引用当前稿未声明的上游记录时，将所需记录及其依赖提取为 `ContextRecords`，用 `context.recordsRef` 指向该文件并在 `inputs` 和 `files` 同时登记。例如解释稿引用内容单元时，提取所用的 `units` 及其前置单元。完整上游草稿含额外字段，不能直接用作 `recordsRef`。同一对象在上下文和当前结果中只声明一次。引用原段时，在当前结果的 `sources` 和 `files` 带齐对应来源、快照及相对图片。

从[已准备 Python 锁定依赖的仓库根目录](../../../docs/usage.md#安装与工程目录)运行以下命令。`task` 指向结果文件所在目录。

```sh
uv run --locked --no-sync vkf authoring validate "$task/result.json"
uv run --locked --no-sync vkf authoring export "$task/result.json" --output "$task/views"
```

[validate_authoring](../../../src/vkf/authoring/validate.py) 返回格式、哈希及引用诊断。按诊断修复当前结果和文件清单后复查，交付结果 JSON、依赖和可读 `working.md`。校验通过后仍按该能力核对来源和表达。解释和分镜的观众稿使用[脚本入口](../../vibe-script/references/script.md#观众稿导出)。
