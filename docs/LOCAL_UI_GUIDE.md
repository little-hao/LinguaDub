# LinguaDub 本地 UI 使用教程

## 1. 适用范围

本地 UI 用于在同一台 Mac 上管理 LinguaDub 任务，包括：

- 通过本机视频路径创建英语或日语任务；
- 查看任务状态、阶段、磁盘、内存和 swap；
- 串行继续或取消任务；
- 下载和导入转写/翻译审校 TSV；
- 配置并试听本人、明确授权、许可或合成音色参考；
- 查看实际配音后端、Qwen 通过数、系统音色回退数和 CER；
- 预览任务登记的音频、视频并下载其他产物。

UI 不会上传或复制源视频，也不会替代 FFmpeg、Whisper、翻译模型和 TTS 的本机配置。

## 2. 启动前准备

进入项目目录并安装已锁定依赖：

```bash
cd "/absolute/path/to/LinguaDub"
uv sync --frozen --extra dev
```

按本机实际位置设置工具。只影响当前终端，不修改全局 shell 配置：

```bash
export LINGUADUB_FFMPEG=/absolute/path/to/ffmpeg
export LINGUADUB_FFPROBE=/absolute/path/to/ffprobe
export LINGUADUB_WHISPER=/absolute/path/to/whisper-cli
export LINGUADUB_WHISPER_MODEL=/absolute/path/to/ggml-small-q5_1.bin
export LINGUADUB_MLX_TTS=/absolute/path/to/mlx_audio.tts.generate
```

先执行环境检查：

```bash
uv run linguadub doctor
```

`ready_for_media` 和 `ready_for_transcription` 应为 `true`。使用 Qwen 音色克隆时还应确认 `ready_for_qwen`。

## 3. 启动界面

```bash
uv run linguadub ui
```

程序会输出类似地址并自动打开浏览器：

```text
http://127.0.0.1:8765/?token=<随机会话令牌>
```

无图形环境或不希望自动打开浏览器时：

```bash
uv run linguadub ui --no-open
```

端口被占用时可指定其他端口：

```bash
uv run linguadub ui --port 8877
```

不要使用 `0.0.0.0`、局域网地址、反向代理或公网隧道。UI 只允许 `127.0.0.1`、`localhost` 或 `::1`。

## 4. 新建任务

在“新建任务”区域填写：

1. **视频绝对路径**：例如 `/Users/name/Videos/demo.mp4`；
2. **语言**：选择英语或日语；
3. **标题**：可选；
4. 点击“创建”。

创建时会检查文件存在性和磁盘余量，并记录文件大小与 SHA-256。源视频保持原位，不会复制到 `jobs/`。

如果浏览器文件管理器只显示文件名，请在 Finder 中按住 Option 后右键复制路径，或将文件拖入终端取得绝对路径，再粘贴到页面。

## 5. 首次转写

打开任务详情，保持默认选项：

- TTS：`system`；
- 翻译：`manual`；
- 中文音色：`Tingting`；
- 语速：`160`。

点击“继续”。后台固定只有一个 worker，会依次执行媒体探测、音频提取和 Whisper 转写，然后停在 `transcript_review`，等待人工批准。

页面每5秒刷新任务列表。任务详情会显示当前阶段、耗时、任务大小、内存空闲率和 swap。

## 6. 转写审校

任务到达 `transcript_review` 后：

1. 点击“下载转写 TSV”；
2. 用 Numbers、Excel 或支持 UTF-8 TSV 的编辑器打开；
3. 校正 `source_text`；
4. 多说话人任务在 `speaker` 列填写 `spk-01`、`spk-02` 等；
5. 不要修改 `id`、`start_ms` 或 `end_ms`；
6. 保存为 TSV；
7. 页面“导入阶段”选择 `transcript`；
8. 选择文件并点击“导入审校 TSV”。

导入时会严格校验 ID、时间码和说话人标识。批准文本写入新的 `transcript.approved.jsonl`，不会覆盖原始转写。

## 7. 翻译审校

### 手工翻译

翻译后端保持 `manual`，再次点击“继续”。系统会生成空白翻译草稿并停在 `translation_review`。

1. 点击“下载翻译 TSV”；
2. 在 `zh_text` 填写简体中文；
3. 不要修改 ID、时间码和已批准的 `speaker`；
4. 页面“导入阶段”选择 `translation`；
5. 选择 TSV 并导入。

### 本地自动翻译草稿

先在启动 UI 的同一终端配置本机 OpenAI-compatible 服务：

```bash
export LINGUADUB_TRANSLATION_BASE_URL=http://127.0.0.1:18080
export LINGUADUB_TRANSLATION_MODEL=/absolute/path/or/local-model-name
export LINGUADUB_TRANSLATION_DISABLE_THINKING=true  # 仅用于支持 /no_think 的模型
uv run linguadub ui
```

任务详情将翻译后端改为 `local-openai` 后点击“继续”。自动结果只生成草稿，仍必须下载、人工检查并重新导入。

## 8. 配置授权音色参考

Qwen 跨语言音色合成需要为每个说话人配置一段授权参考音。在任务详情的“授权音色参考”区域填写：

- 说话人标识：必须与审校 TSV 的 `speaker` 完全一致；
- 开始和结束毫秒：总时长必须为 3–8 秒；
- 逐字原文：必须与参考音实际语音一致，日语可直接填写日文（包含假名）；
- 授权类型：本人、明确授权、许可材料或合成音色。

点击“截取参考音”后，任务会进入与其他模型阶段共用的串行队列。完成后，页面显示授权类型、时间区间、逐字原文和可播放的 WAV；页面不返回本机绝对路径。

如需自动化，仍可在终端执行：

```bash
uv run linguadub select-voice <job-id> \
  --speaker spk-01 \
  --start-ms 1000 \
  --end-ms 6000 \
  --ref-text "与参考音逐字一致的原文" \
  --authorization self
```

`authorization` 只能使用：

- `self`：本人声音；
- `explicit`：明确授权；
- `licensed`：许可材料；
- `synthetic`：合成音色。

不要克隆未授权真实人物的声音。使用 `system` 系统音色时可不配置参考音。

## 9. 配音、对齐、封装与 QC

翻译批准并配置音色参考后，在任务详情选择：

- `system`：macOS 中文音色，资源占用低；
- `qwen`：授权参考音色克隆，必须先正确配置 MLX Audio。

点击“继续”，工作流会串行执行：

```text
synthesize → align → render → qc
```

Qwen 不通过中文回转写 CER 门控或模型执行失败的句子会回退到系统音色。页面的“配音结果”会显示：

- 总句段数、Qwen 通过数和系统音色回退数；
- 实际使用的后端及各自句数；
- 可用 CER 的均值和最大值；
- 存在回退时的脱敏原因类别，例如 `qwen_cer` 或 `qwen_error`。

`qc_passed` 只表示最终封装成品通过时长、响度、真峰值和抽帧等检查，不代表所有句段都由 Qwen 生成。只要系统音色回退数大于 0，“建议下一步”就会要求检查配音结果。错误详情只显示类别，不在页面暴露模型缓存或本机绝对路径。

## 10. 预览与下载成品

任务详情的“媒体与产物”区域会显示：

- 源视频或源音频；
- 对齐后的中文音轨；
- 软字幕视频；
- 硬字幕视频；
- 其他可下载报告和清单。

音视频支持拖动进度播放。UI 只允许访问源文件和任务目录内登记产物；任意路径、未登记文件和目录穿越请求会被拒绝。

## 11. 取消与恢复

点击“取消”后，正在运行的 Whisper、Qwen 或 FFmpeg 会收到取消请求。

已取消的任务会显示取消前状态和“清除取消标记”按钮。只有当该任务不再有排队或运行中的界面动作时才能清除。清除会恢复取消前状态，但不会自动重启流程；确认页面的“建议下一步”后再点击“继续”。

终端等价命令为：

```bash
uv run linguadub uncancel <job-id>
```

## 12. 理解“建议下一步”

任务详情会按实际登记产物提示当前一个操作，包括：继续转写、导出转写审校、生成翻译草稿、导出翻译审校、补齐说话人参考音、配音、对齐、封装、QC 或检查 QC 失败。

该提示不会跳过人工审批门，也不会自动开始任务。Qwen 缺少说话人参考音时会列出具体标识；若选用 `system` 音色，可根据提示直接继续。

## 13. 常见问题

### 页面提示 `valid session token required`

重新从启动终端复制完整的带 `?token=` 地址。每次重启 UI 都会生成新令牌。

### `ffmpeg is required` 或 `whisper model missing`

关闭 UI，在同一终端重新设置对应环境变量，运行 `doctor`，再启动 UI。

### 点击“继续”后停在审校状态

这是设计行为。转写和翻译都必须人工批准，工作流不会自动跳过。

### Qwen 任务失败或 swap 很高

关闭浏览器以外的大型应用，确保 Whisper、翻译模型和 TTS 不同时运行。M1 8GB 的正式策略是模型阶段串行、短进程执行。

### 浏览器无法播放某个产物

确认文件仍存在于任务清单登记位置。非音视频文件会作为附件下载；损坏、任务目录外或未登记的路径会被拒绝。

## 14. 停止 UI

回到启动终端按 `Ctrl-C`。停止 UI 不会删除任务、源视频或已经生成的产物。
