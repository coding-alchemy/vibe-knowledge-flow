# 背景音乐选择、资产与音乐床

从[准备好锁定依赖的仓库根目录](../../../docs/usage.md#安装与工程目录)运行 `uv run --locked --no-sync vkf music`。独立查曲库和生成音乐床只需 Python，导入录音还需 FFmpeg 和 FFprobe。入片时再按[视频制作](../../vibe-video/SKILL.md)准备视频工具链。

## 1. 查找候选

根据受众、用途和偏好，从曲库推荐 2–3 首。有稿件或粗剪时，选一个共同的片中窗口比较，注明起止及配乐在这里的任务，例如保住结论句的否定词，或留出观众判断的空档。沿用已有的片中时间和短语锚点，尚无时间轴时以原句或动作定位。只有简报和曲库时，按同一配乐任务比较候选，例如为面向初学者的解释留出清楚的人声空间。片中落点与人声实混留到有稿件和对应素材时核验。

- **逐首给出可复听的源选段。** 写明曲名、作者、实际录音的版本或文件及来源。录音可取得时，为同一配乐任务选段，给可播放的样音或入口及原录音内的起止时间。指出合适的乐句或事件和需避开的特点，有共同片中窗口时再说明大致落点。用实际听过的范围或源音频测量支撑判断，分别标明已检查和待与人声实混复核之处。源音频测量可帮助定位待听位置，听感须据实际试听。
- **只有目录时给初筛。** 说明逐首匹配依据，注明录音版本、源选段、试听或许可的缺项。可直接复听的选段用于比较，缺音频的候选待取得录音再核对。
- **逐首记录许可范围。** 据具体录音的许可依据，分别写明能否用于预定的成片，以及能否在便携工程包中分发原录音和转码音频。附条件与待核事项。

曲库是本地 JSON，按稳定 ID 区分曲目。查询中的每个词都须出现在标题、作者或标签中，忽略大小写。`--query ""` 返回全部条目。

```sh
catalog_dir=$(mktemp -d)
cat > "$catalog_dir/catalog.json" <<'JSON'
{"schemaVersion":1,"tracks":[{"id":"synthetic","title":"合成示例","creator":"Fixture","sourceUrl":"https://example.com/track","licenseId":"CC0-1.0","licenseUrl":"https://example.com/license","tags":["示例"]}]}
JSON
uv run --locked --no-sync vkf music search --catalog "$catalog_dir/catalog.json" --query 示例
```

`--catalog` 优先。也可在 `~/.config/vibe_config/config` 的现有 JSON 对象中设置 `bgm.catalogPath`。相对路径以配置文件所在目录为基准，支持 `~`。将 `bgm` 合并到原对象，保留原有字段。只有查询读取此设置。

### 采用范围

- **指定曲目或亲选。** 沿用用户的选择。指定录音不可用时，说明原因，把其余候选交回选择。
- **委托代选。** 在获准的候选组中选曲并说明理由。曲目失效时可改选组内其他曲目。整组均不可用时，重新推荐并取得对新组的选择或代选授权。只委托选曲时交付选择及依据即可。
- **[默认配乐](../../vibe-knowledge-flow/references/creative-workflow.md#默认配乐与旁白)。** 优先复用适合本片的已认可曲目，否则直接从当前合格候选代选，混入待审视频，附曲名、理由和试听入口。缺少可用曲目或许可依据时说明缺项，先给画面时标为无配乐草稿。

采用前核对具体录音及选段，按实际试听范围记录听感。分别核实成片使用与便携工程分发原录音及转码音频的许可，保存依据。仅核清成片使用时，注明工程包分发待核。提供试听样音时也核对该用途。许可无法按支持的类型如实登记时，保留核查结果，停止导入。

## 2. 导入和生成音乐床

已有 `MusicAsset` 和配套资产根时可直接复用。以下示例创建合成录音和虚构的来源说明。实际导入时用 `evidenceFiles` 指向元数据文件所在目录下的本地证据，`usageNotes` 记录两项用途的核查依据。许可字段支持 `CC0-1.0` 和 `CC-BY-4.0`。

```sh
demo=$(mktemp -d)
music_root="$demo/assets"
music_json="$demo/music.json"
ffmpeg -nostdin -v error -f lavfi -i 'sine=frequency=440:duration=2' -c:a pcm_s16le "$demo/original.wav"
printf '<p>Synthetic test only</p>\n' > "$demo/evidence.html"
cat > "$demo/metadata.json" <<'JSON'
{
  "schemaVersion": 1,
  "title": "合成示例",
  "creator": "Fixture",
  "sourceUrl": "https://example.com/track",
  "licenseId": "CC0-1.0",
  "licenseUrl": "https://example.com/license",
  "acquiredAt": "2026-11-11T10:00:00+08:00",
  "checkedAt": "2026-11-11T10:01:00+08:00",
  "checkedBy": "Fixture",
  "attribution": "合成示例 · Fixture",
  "usageNotes": "合成测试素材，用于示范成片与便携工程。",
  "evidenceFiles": ["evidence.html"]
}
JSON
uv run --locked --no-sync vkf music import \
  --file "$demo/original.wav" --metadata "$demo/metadata.json" --asset-root "$music_root" \
  > "$music_json"
```

独立资产交付导入成功的 `$music_json` 及 `$music_root` 下该曲目的完整目录。JSON 中的 `audio` 和 `provenance` 路径相对于资产根。保留原录音、规范化 WAV、来源记录和证据的相对路径。规范化输出为 48 kHz、16-bit、双声道 PCM，单声道源等量复制到两声道。

### 独立音乐床

按 [MusicRequest](../../../src/vkf/music/models.py) 编排。以下示例沿用上面的变量，输出到尚不存在的 `out` 目录。

```sh
uv run --locked --no-sync python - "$demo" "$music_json" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
asset = json.loads(Path(sys.argv[2]).read_bytes())
request = {
    "schemaVersion": 1,
    "totalSamples": 48000,
    "placements": [{
        "id": "bed", "music": asset, "startSample": 0, "endSample": 48000,
        "sourceStartSample": 24000, "sourceEndSample": 72000,
        "gainDb": -18, "fadeInSamples": 4800, "fadeOutSamples": 4800,
        "duckingDb": -8,
    }],
    "speechIntervals": [{"startSample": 12000, "endSample": 28800}],
    "range": {"startSample": 4800, "endSample": 43200},
}
(root / "request.json").write_text(json.dumps(request), encoding="utf-8")
PY

uv run --locked --no-sync vkf music render \
  --request "$demo/request.json" --asset-root "$music_root" --output "$demo/out"
```

所有区间按每声道 48 kHz 样本计，含起点、不含终点。示例把源录音的 0.5–1.5 秒放在片中 0–1 秒，用 `speechIntervals` 和 `duckingDb` 在旁白处降低音乐音量。`range` 只截取片中 0.1–0.9 秒，输出 38,400 个样本，循环、淡化和降音量沿整段时间计算。播放区间须在总时长内且互不重叠。选段不够长时缩短播放或开启循环，循环交叉淡化须短于选段的一半。

交付 `bgm.wav`（仅音乐）、`music-credits.md`（本段用曲与工程素材）和 `result.json`（音频、署名引用与实际用曲）。在 Python 中可直接调用[查询](../../../src/vkf/music/catalog.py)、[导入和核验](../../../src/vkf/music/assets.py)与[音乐床生成](../../../src/vkf/music/render.py)。

## 3. 采用到短片

按[素材接入](../../vibe-knowledge-flow/references/project.md#接入独立素材)迁入选定的原曲资产。`--task-dir` 传导入时的 `$music_root`，`--from` 传 `$music_json`。单独生成的音乐床可供试听，影片按轨道重新计算混音。

默认一首曲子贯穿全片和镜头切换，明确的情绪转折可另换曲。可先用无旁白+BGM 制作代表片段。检查音乐进入、讲话时的音量、恢复和退出，需要循环时试听接缝。只改音乐时复用已有旁白与时间证据。

1. 把 `materialize music` 返回的 `asset.audio` 放进 `tracks[].asset`，把 `asset.provenance` 放进 `tracks[].licenseRef`，路径已相对工程。若直接以工程内的 `music/` 为根导入，则在导入输出的 `audio.path` 和 `provenance.path` 前加一次 `music/`。保留存证文件原字节。
2. 给轨道填写 `id`、`kind: "bgm"`、`start`、`end` 和 `gainDb`。起止用已有段落或短语 TimeRef，贯穿全片时从首段 `start` 到末段 `end`。沿用试听方案时，源选段仍按样本计，`loopCrossfadeFrames`、`fadeInFrames`、`fadeOutFrames` 改按帧填写，30 fps 下每帧 1,600 样本。按需设置 `loop` 和 `duckingDb`。
3. 按[保存 Film](../../vibe-knowledge-flow/references/project.md#保存与核对-film)采用轨道。用 `vkf timeline` 检查时间，按[视频制作](../../vibe-video/references/production.md#构建恢复与预览)渲染代表片段。音乐不能超出成片或与另一条 BGM 重叠。源不足时缩短范围或显式开启循环。削波错误可通过降低音乐增益后重渲处理。
4. 实际试听对应构建的 `mix.wav` 或 MP4。含音乐的构建使用立体声，即使当前片段正好没有音乐。怀疑音乐遮词时，对照同一词的干声和实际混音，沿编译时间轴记下短语、片中样本和相应源乐句。单个重拍撞词先试移音乐入点，整段编配繁忙先试同曲换段，持续偏响试调增益。循环突兀时分别查接缝、乐句重启和片尾截断。固定干声、画面和试听条件，每轮只改一个因素，复听原词、邻句、回升、接缝和片尾。
5. 定位源乐句使用规范化 48 kHz 音频的半开区间 `[sourceStartSample, sourceEndSample)`。独立 `bgm.wav` 可核对音乐床。Film 的自动降音量按整条旁白录音的排程区间计算，句内停顿仍在该区间内。需要逐字避让时先试选段或移动入点，现有控制仍不足时交回未解决的区间。将试听结果和未检查的窗口按[正式审阅](../../vibe-video/references/creative-review.md)绑定实际 WAV、短语和范围。
6. 用户要求正式导出时，核实三类审阅通过且许可允许分发全部音乐资源，按[交付说明](../../vibe-video/references/delivery.md)导出。交付包括最终混音、冻结署名和全部音乐资源。仅局部出片时，署名中的用曲范围与工程素材范围分别列明。
