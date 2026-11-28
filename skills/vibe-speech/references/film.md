# 影片旁白采用

从[已准备公共环境的仓库根目录](../../../docs/usage.md#安装与工程目录)运行命令。

选定读法改变口播文本，或要拆合已绑定旁白的短语时，按[定稿同步与录音复用](preparation.md#定稿同步与录音复用)处理。

## 工程内准备与绑定

选择 Film 的 `speech` 段，按[脚本台词规则](../../vibe-script/references/script.md#分镜与台词)核对短语。需要生成或本地对齐时先读[命令配置](configuration.md)。

按[语音预设格式](preparation.md#语音预设与独立合成)在内容工程内保存 `voice.json`。`vkf audio prepare --preset` 的路径相对于工程，其他 `--file`、`--evidence` 参数相对于命令工作目录。

```sh
uv run --locked --no-sync vkf audio providers
uv run --locked --no-sync vkf audio prepare "$project" --segment intro --preset voice.json
uv run --locked --no-sync vkf audio status "$project"
```

准备命令输出每段的状态、候选 ID 和工程相对试听路径。有可靠锚点才可采用。指定已配置的 `--aligner <id>` 执行对齐。已有候选可通过 `--candidate <id>` 重新对齐。外部音频使用 `--file <path>`，只接一个段落。已有测量证据可用 `--evidence <path>` 导入；证据格式见 [TimingResult 与 EvidenceDocument](../../../src/vkf/audio/models.py)。证据依赖相对于证据文件目录。

```sh
uv run --locked --no-sync vkf audio bind "$project" --candidate "$candidate" --expected "$draft_hash"
```

`needs-alignment` 候选可先试听。调整读法后只重做对应段落。生成复用、重试和费用边界见[独立语音准备](preparation.md)。绑定使用原始草稿字节哈希。冲突时重读，若该段实际口播、显示文案和短语身份仍对应候选，可基于新哈希采用。


## 采用普通任务目录的候选

工程采用独立候选时，显式选择目标段和原始草稿哈希。短语 ID 不同，使用 JSON 对象将候选 ID 映射到目标 ID。采用会复制并核验语音与证据，保留样本区间，按目标完整短语重建证据指纹。只改字幕或关键标记时可以复用原音频。改变口播边界时先重对齐。

```sh
uv run --locked --no-sync vkf audio bind "$project" --from "$task" --candidate "$id" \
  --segment intro --phrase-map "$mapping" --expected "$draft_hash"
```

采用后按[视频制作](../../vibe-video/references/production.md)执行 `vkf timeline`，核对编译出的字幕与时间，再按所需范围执行 `vkf render`。预览以实际构建的 WAV 时钟播放。正式音画审阅与导出见[视频审阅](../../vibe-video/references/creative-review.md)，便携重渲使用冻结音频和证据。
