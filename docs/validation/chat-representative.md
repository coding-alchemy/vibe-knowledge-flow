# 聊天代表片段验证

> v1 历史记录。命令、代码和测试路径对应提交 `643e1c0`。
> 历史本地验证记录：内容工程、来源素材和构建证据仅在本地保留，不随仓库分发。

本片用同一条杭州徒步消息演示四个步骤。先完整读消息，再从经历和感受中选一个话头，接着组合陈述与提问，最后根据回应决定轻接或收尾。四镜的名义帧区间为 `[0,270)`、`[270,660)`、`[660,1110)`、`[1110,1560)`。第一处进入转场为 `[258,270)`。原文消息卡和附着标签跨镜保留，新编回应在画面上标为「情境示例」。

## 可复核产物

在仓库根目录运行 `npm run cli -- storyboard projects/chat` 和 `npm run cli -- render projects/chat --draft`。提纲与分镜同批发布到 `projects/chat/builds/storyboard/<draftHash>/`。本次工作稿 SHA-256 为 `126699c224800b19a0d3ecf76d5024dcbda62420f1f5a1ff1c05c24cd003911d`。除另行注明外，以下证据路径相对 `projects/chat/builds/task10-review1-evidence/`，构建输出另列相对工程路径。

- 代表构建 `a1d735d4245faa65dc649350-bae8b2d2-d559-4086-9989-348cafeb9c47`，冻结修订 `f7b5128f0792fe0cef426c1947c3962c5b96b91bcfe01a2d66a833e4c3991a30`。成片位于工程的 `builds/a1d735d4245faa65dc649350-bae8b2d2-d559-4086-9989-348cafeb9c47/video.mp4`，SHA-256 为 `415c315459d347cd0b0bf511ee8ed228a39b035838e4842b868a772e33d7c3fe`。
- `render.json` 记录各阶段、复核状态和输出。Chromium 出帧用时 82.586 秒，构建清单记录 89.656 秒。FFmpeg 9.0.2 输出 1920×1080、30 fps、1,560 帧、52.000 秒的 H.264 视频。`ffprobe.json`、`media-proof.json` 和 `decoded.pcm` 记录 48 kHz 单声道 AAC，解码后 2,496,000 个样本全为零。屏幕文案已进入画面，口播字幕文件为空。
- `contact.png` 从最终 MP4 顺序抽取帧 0、150、264、370、470、640、715、820、940、1175、1290、1559，Agent 已查看这 12 幅画面。首版有 10 个文字淡入中点对比度告警，改为全不透明的短位移后，最终 40 个布局采样帧均无告警。首版证据保留在 `projects/chat/builds/task10-evidence/first-render.json` 和同目录的 `first-contact.png`。复查后重渲的第 1410 帧另存为 `last-shot.png`，轻接情境用「山脊上看见了西湖」回答上一镜的具体问题，再以「难怪你觉得值」回应。与上一版逐帧比较，只有新文案开始显示后的 `[1155,1560)` PNG 哈希发生变化。
- Chromium 预览在本机连续播放，实测显示第 145、470、940、1410 和 1559 帧，保存为 `playback-*.png`。记录在 `preview-check.json`，页面错误为零，请求均为本机预览 Origin。Agent 对照了关键画面与文字；全范围的人类内容、视觉和音画审阅及正式交付仍待完成。此构建为草稿，审阅清单保留 `REVIEW_REQUIRED`。提纲和两主题关键帧已留存供审阅，构建完成前未取得用户评阅。

## A1–A8

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| A1 来源与取舍 | 技术检查完成。预览逐条读取六个冻结引文，覆盖原话、选一个话头、相关自我分享、轻接和可退出条件。提纲标记五个使用单元与两个未使用单元。 | `outline.md`、`storyboard.md`、`preview-check.json` 的 `quotes` |
| A2 代表片段 | 静音范围通过媒体与布局检查。四镜共 52 秒，保留原话、线索和回复条件。真实中文旁白按用户决定延期。 | 代表构建、`contact.png`、`playback-*.png`、`media-proof.json` |
| A3 顺序与直接定位 | 在同一冻结输入直接出帧 258、264、270、307、315、799、1360，与连续出帧 PNG 逐字节一致。相机 x 在首处转场取 0、6、12，原话相对卡片的偏移保持 (44,78)。 | `seek-*/00000000.png`、`preview-check.json` 的 `compared` |
| A4 关键锚点 | 真实口播和逐句试听延期。静音段用帧边界检查文案与动作，离线 CLI fixture 验证带真实 WAV 字节的录音绑定、短语和全范围审阅门槛。 | `timeline.json`、`preview-check.json`、`tests/e2e/workflow.test.ts` |
| A5 主题与底色 | 暖纸、清晰图解及清晰图解加 `#e9f1fb` 用同一组对象和时间轴，各检查 40 个关键帧，均无越界、溢出、遮挡或对比度诊断。预览临时样式取消后工作稿字节一致。 | `preview.png`、`preview-custom-background.png`、`clear-diagram-*.png`、`custom-background-*.png`、`preview-check.json` |
| A6 加长口播 | 真实口播前后验证延期。离线录音校验覆盖请求文本变更与旧录音拒绝，时间轴覆盖采样重排和锚点冲突。 | `src/narration/audio.test.ts`、`src/timeline/compile.test.ts` |
| A7 位置变更 | 上一版静音样片的独立工程副本的 `[630,830)` 把提问卡移右 48 px。前段 `chat-notice [630,660)` 全帧字节一致，`chat-answer [660,830)` 重建。第 820 帧变化，平移后的标签裁剪像素保持一致。 | 基线 `3da21f6800fe3c10920ec66e-94bb0d47-a682-4bb9-a438-e2e101a3cef9`、修改 `770c43ee735def0f3176ea85-a09ddabc-be94-4a83-891b-5f1b72fac57a`、旧证据目录 `projects/chat/builds/task10-evidence/` 的 `position-*.png` 与 `cache-check.json` |
| A8 中断恢复 | 同一上一版副本换底色后中断第二组出帧，恢复同一构建与冻结修订。首组 30 张 PNG 的哈希和纳秒修改时间一致，未完成的第二组重建。此前的片段 MP4 哈希保持。正式交付指针保护由 Task 7、8 既有验证和发布测试覆盖，本副本无正式交付指针。 | `d86f3214decfe372722b6510-cc712fe5-3362-4e51-b627-ecf5cd51bee8`、旧证据目录的 `cache-interrupted.json`、`cache-resumed.json`、`cache-check.json`、[执行报告](execution-report.md) |

公开 CLI 端到端测试使用固定离线录音，依次执行 `init`、`import`、`save`、`storyboard`、`timeline`、`render`、`status`、`review`、`export`。测试确认输出清单和当前交付指针均引用渲染构建。聚焦测试 4 项、全量 25 个测试文件 131 项及 TypeScript 类型检查通过，最终命令与输出见 `verification.log`。

重建时需要能读取 `sources[0].originalPath`。按 v1 的 CAS 保存流程将本地保留的快照另存为工程内 `inputs/chat-guide.md` 并用 CAS 保存新原始路径，独立验证目录的 `[0,1)` 重渲成功。第 0 帧 SHA-256 与代表构建一致，为 `0a1dfb9c6af625d59e98a9e58492029a40b6ebd9d20b513b48c6ce25da27fce7`。见 `relocated.json`。
