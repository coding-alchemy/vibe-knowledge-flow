# Film 工程与结果采用

从仓库根目录执行。内容工程位于 Git 忽略目录或仓库外，参见[公共环境](../../../docs/usage.md)。`film.json` 是已采用成片的唯一工作稿，提纲和分镜由它派生。

## 来源

以下示例使用唯一目录，方便在已有工程旁试跑。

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

核验任务结果及依赖，再采用明确选定的来源、视觉和音乐。

```sh
uv run --locked --no-sync vkf materialize sources "$project" --task-dir "$task" --from "$task/bundle.json"
uv run --locked --no-sync vkf materialize visual "$project" --task-dir "$visual_task" --from "$visual_task/result.json"
uv run --locked --no-sync vkf materialize music "$project" --task-dir "$music_task" --from "$music_task/asset.json"
uv run --locked --no-sync vkf save "$project" --from "$candidate_film" --expected "$draft_hash"
```

前三个命令分别返回来源、视觉或音乐的工程内引用。调用者把明确采用的记录组成完整 Film 候选，最后一次 CAS 保存。已有对象需要替换时明确选定目标，并同步已知引用。语音使用 [专用采用命令](../../vibe-speech/references/film.md)，可在保留样本时间的同时映射短语 ID。

音乐资产的轨道字段见[音乐轨道](../../vibe-music/references/music.md#3-采用到短片)。

## 保存与核对 Film

采用 `ContentDraft` 时使用选定单元和已迁入的来源引用。将 `StoryboardDraft` 的段落、对象和镜头计划落实为 Film 的 `segments`、`entities`、`actions`、`shots`：屏幕文案落实到可见实体，变化落实到动作或可见区间，观察意图落实到 `Shot.observation`。复用视觉资产的稳定 ID；资产模式按分镜补可见区间，带时序结果核对所用锚点后接入。字段见 [Film 模型](../../../src/vkf/model/film.py)，最小候选见[静音示例](quickstart.md)。

`save` 使用读取工作稿时的**原始字节 SHA-256**做 CAS 保存。手工编辑候选时，可先用 `shasum -a 256 "$project/film.json"` 获取该值。遇到 `DRAFT_CONFLICT` 时重读工作稿，合并现有修改，再以新的哈希保存。

用 `uv run --locked --no-sync vkf validate "$project"` 检查草稿结构与引用。用 `uv run --locked --no-sync vkf storyboard "$project"` 在 `builds/storyboard/<draftHash>/` 生成从 Film 派生的 `outline.md` 和 `storyboard.md`。

保存使用项目写锁，沿用现有入口。静音或已有有效语音的影片可交给[视频制作](../../vibe-video/references/production.md)执行 `timeline` 和 `render`。编译使用实际语音锚点，音乐床用编译后的样本区间。必要时运行 [v1 迁移](#迁移静音-v1-工程)。

## 迁移静音 v1 工程

静音 v1 工程可复制迁移到一个尚不存在的目标目录。

```sh
uv run --locked --no-sync vkf migrate projects/legacy --to projects/legacy-v2
uv run --locked --no-sync vkf validate projects/legacy-v2
```

查看新工程的 `migration-report.json`，核对来源、引用、字段变化和未迁入的旧记录。原工程与旧交付包保留原格式。有语音段、BGM 或 SFX 声明的 v1 工程会返回诊断并拒绝发布副本。继续使用有声 v1 工程或旧构建时，用 `643e1c0` 的隔离 checkout 和匹配工具链，或使用旧交付自带的运行代码。兼容范围见[迁移与历史构建](../../../docs/implementation.md#compatibility)；旧命令与声学约束应查对应提交中的文档，不用于解释当前实现。
