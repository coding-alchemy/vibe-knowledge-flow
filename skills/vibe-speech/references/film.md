# 影片旁白采用

从[已准备公共环境的仓库根目录](../../../docs/usage.md#安装与工程目录)运行命令。

改动已绑定的短语时，包括只改字幕或关键标记，先按[定稿同步与录音复用](preparation.md#定稿同步与录音复用)处理。已有独立候选时直接看[跨目录采用](#采用普通任务目录的候选)。

## 工程内准备与绑定

选择 Film 的 `speech` 段，按[脚本台词规则](../../vibe-script/references/script.md#分镜与台词)核对短语。需要生成或本地对齐时先读[命令配置](configuration.md)。

生成时按[语音预设格式](preparation.md#语音预设与独立合成)在工程内保存 `voice.json`。`--preset` 相对于工程，`--file`、`--evidence` 相对于命令工作目录。导入已有录音时用 `--file <path>` 替换预设参数。

```sh
uv run --locked --no-sync vkf audio providers
uv run --locked --no-sync vkf audio prepare "$project" --segment intro --preset voice.json
uv run --locked --no-sync vkf audio status "$project"
```

从 `prepare` 返回的 `items` 逐段读取 `state`、`candidateId`、工程相对的 `listeningPath` 和诊断。工程命令要求所有段都为 `ready` 才退出 0。即使生成作业已成功，仍可能返回 `needs-alignment` 和退出码 1。保留可试听的音频，按[时间证据](preparation.md#时间证据)补对齐。文件导入和候选复用每次只处理一段。

```sh
uv run --locked --no-sync vkf audio prepare "$project" --segment intro --candidate "$candidate" --aligner "$aligner"
```

已有 `ready` 候选时直接绑定，补对齐后使用新返回的 `candidateId`。`draft_hash` 取核对过的工作稿原始字节 SHA-256，例如本次 `prepare` 返回的 `draftHash`。

```sh
uv run --locked --no-sync vkf audio bind "$project" --candidate "$candidate" --expected "$draft_hash"
```

作业状态和费用边界见[作业复用与重试](preparation.md#作业复用与重试)。遇到 `DRAFT_CONFLICT` 时重读，确认目标段、语言和完整短语指纹仍匹配后再用新哈希绑定。

## 采用普通任务目录的候选

独立候选须有有效锚点，语言及按顺序逐条比对的 `speechText` 须与目标段一致。短语 ID 相同可省略 `--phrase-map`。不同时，`mapping` 指向 JSON 文件，按原顺序将全部候选短语 ID 一一映射到目标短语 ID，如 `{"line1":"intro-1"}`。绑定会复制并核验语音与证据，保留样本区间，按目标完整短语重建证据指纹。

```sh
uv run --locked --no-sync vkf audio bind "$project" --from "$task" --candidate "$id" \
  --segment intro --phrase-map "$mapping" --expected "$draft_hash"
```

## 绑定后核对

两种绑定都使用目标工程最新核对的草稿哈希。逐段绑定时沿用上次返回的 `draftHash`。按[视频制作](../../vibe-video/references/production.md)执行 `vkf timeline`，核对编译出的字幕与时间。需要出片时再执行 `vkf render`，用实际混音复听关键短语和停顿。正式音画审阅与导出见[视频审阅](../../vibe-video/references/creative-review.md)。
