# Film 工程与结果采用

从仓库根目录执行。内容工程位于 Git 忽略目录或仓库外，参见[公共环境](../../../docs/usage.md)。`film.json` 是已采用成片的唯一工作稿，提纲和分镜由它派生。

## 来源

已有[固定来源包](../../vibe-content/references/sources-and-analysis.md#固定来源)时，直接按[接入独立素材](#接入独立素材)采用。手头是原 Markdown 时可用 `import` 登记到 Film。以下为独立的合成示例。

```sh
mkdir -p projects
project=$(mktemp -d projects/quick-start.XXXXXX)
uv run --locked --no-sync vkf init "$project"
mkdir -p "$project/inputs"
printf '# 圆片演示\n\n左盒有两片，右盒为空。\n' > "$project/inputs/source.md"
uv run --locked --no-sync vkf import "$project" "$project/inputs/source.md"
```

现有工程可直接设置 `project` 并执行 `import`。Markdown 中的图片应使用可读取的本地相对路径。导入会保留原字节和图片的相对关系，返回来源 ID、快照路径及可能受新版本影响的 `staleUnitIds`。迁移后重复导入，或在旧路径已不存在时从新路径导入，如果 Markdown 和全部相对图片均与登记快照一致，就沿用原 ID 和快照，草稿保持原字节。构建仍需读取草稿登记的原文路径。使用新版本时逐项检查旧引用，再更新相应单元和实体。

将自己的工程迁到新目录时，如果旧 `originalPath` 已不可用，把原 Markdown 和相对引用的图片复制到新工程 `inputs/` 下，保持相对关系。用 CAS 保存相应 `originalPath` 的新路径，保留冻结快照路径、来源 ID、哈希和引用偏移。正式导出的便携工程已经带有可独立重渲的输入。

## 接入独立素材

新工程先执行 `uv run --locked --no-sync vkf init "$project"`。按需执行以下命令，核对返回的工程内引用。`materialize` 只迁入和核验资源，采用的记录还要合并到 Film。

```sh
uv run --locked --no-sync vkf materialize sources "$project" --task-dir "$task" --from "$task/bundle.json"
uv run --locked --no-sync vkf materialize visual "$project" --task-dir "$visual_task" --from "$visual_task/result.json"
uv run --locked --no-sync vkf materialize music "$project" --task-dir "$music_root" --from "$music_json"
```

- 来源传捕获时的 `SourceBundle` 和任务根，使用返回的 `sources`。由 `ContentDraft` 选取所需单元及其前置单元。
- 视觉传[视觉草稿](../../vibe-visual/references/visual.md#校验与交付)和任务根，使用返回的 `entities`，带时序时还有 `actions`、`shots`。
- 音乐传[导入时的资产根和资产 JSON](../../vibe-music/references/music.md#2-导入和生成音乐床)，用返回的 `asset` [配置轨道](../../vibe-music/references/music.md#3-采用到短片)。

## 保存与核对 Film

读取 `film.json` 时取同一份**原始字节的 SHA-256** 作为 `draft_hash`。把选定结果合并为完整候选 `candidate_film`，保留其余内容和稳定 ID。替换已有对象时同步其引用。字段见 [Film 模型](../../../src/vkf/model/film.py)，最小候选见[静音示例](quickstart.md)。

将 `StoryboardDraft` 的段落、对象和镜头计划落实为 Film 的 `segments`、`entities`、`actions`、`shots`。上屏文案落实到可见实体，变化落实到动作或可见区间，动作后的观察停顿按 `Shot.observation` 设置。资产模式按分镜补可见区间，带时序结果核对所用锚点。按[图形与变化](../../vibe-visual/references/visual.md#图形与变化)补齐核心单元的 `visualEvidence`。改动已有录音绑定的短语时，先按[定稿同步与录音复用](../../vibe-speech/references/preparation.md#定稿同步与录音复用)处理。

用项目写锁和 CAS 保存候选。

```sh
uv run --locked --no-sync vkf save "$project" --from "$candidate_film" --expected "$draft_hash"
```

需要绑定旁白时，在目标语音段保存后按[影片旁白采用](../../vibe-speech/references/film.md)操作。`save` 和 `audio bind` 成功后，下一次基于该版本写入时用返回的新 `draftHash`。遇到 `DRAFT_CONFLICT` 时重读工作稿、合并并重新核对后再试。

用 `uv run --locked --no-sync vkf validate "$project"` 检查草稿结构与引用。用 `uv run --locked --no-sync vkf storyboard "$project"` 在 `builds/storyboard/<draftHash>/` 生成从 Film 派生的 `outline.md` 和 `storyboard.md`。

需要制作时，将无旁白或已有有效语音绑定的影片交给[视频制作](../../vibe-video/references/production.md)执行 `timeline` 和 `render`。编译使用实际语音锚点，音乐床用编译后的样本区间。

## 迁移静音 v1 工程

静音 v1 工程可复制迁移到一个尚不存在的目标目录。

```sh
uv run --locked --no-sync vkf migrate projects/legacy --to projects/legacy-v2
uv run --locked --no-sync vkf validate projects/legacy-v2
```

查看新工程的 `migration-report.json`，核对来源、引用、字段变化和未迁入的旧记录。原工程与旧交付包保留原格式。有语音段、BGM 或 SFX 声明的 v1 工程会返回诊断并拒绝发布副本。继续使用有声 v1 工程或旧构建时，按旧交付自带的运行代码和说明操作，或从历史构建记录核实对应的可用源码版本，在隔离目录使用匹配工具链。兼容范围见[迁移与历史构建](../../../docs/implementation.md#compatibility)。
