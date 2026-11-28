# LinguaDub v0.1 正式开发架构

状态：架构定稿  
日期：2026-11-28  
目标平台：macOS 14+，Apple Silicon；基准机为 MacBook Air M1 8GB

## 1. 架构结论

LinguaDub v0.1 采用**本地优先的模块化单体 + 阶段进程隔离 + 文件型任务状态**。

不采用微服务、Docker、Electron、常驻模型服务或并行推理。核心流程由一个 Python 3.11 CLI 编排器控制；FFmpeg、whisper.cpp 和 MLX Audio 均作为独立子进程运行。每个阶段写出结构化产物并退出，下一阶段只读取已确认的文件。这样既能在 8GB M1 上运行，也便于新手定位问题、重跑单个阶段和恢复中断任务。

v0.1 的产品边界是：

- 输入英文或日文单人/少说话人视频；
- 输出中文硬字幕 MP4、可选中文配音 MP4、SRT、逐句清单和 QC 报告；
- 默认完全本地，不上传输入视频和音色；
- 翻译层可人工修订，并预留本地/在线适配器，但不把未经实测的翻译模型写死进核心；
- 音色克隆是可选能力，不是必过能力；中文可懂度不达标时自动回退到非克隆中文音色。

## 2. 实测依据

基准机：Apple M1、8GB 统一内存、macOS 15.7.7。

| 项目 | 英语样本 | 日语样本 | 架构影响 |
|---|---:|---:|---|
| 视频时长 | 36.874s | 43.805s | 以 30–60 秒短任务为首个验收尺度 |
| Whisper small Q5_1 热推理 | 6.31s | 8.47s | small Q5_1 作为默认 ASR |
| Whisper 峰值 RSS | 442MiB | 465MiB | ASR 可稳定本地运行 |
| TTS 输出时长 | 29.280s | 35.360s | 必须逐句做时长约束 |
| TTS 处理时间 | 48.04s | 35.48s | TTS 是主要耗时阶段 |
| MLX 峰值内存 | 7.75GB | 8.57GB | TTS 必须独占、串行、短进程 |
| 对齐速度倍率 | 0.7941 | 0.8072 | 整段拉伸约 24–26%，不可作为正式策略 |
| TTS 后 swap | 9.85GB | 10.30GB | 禁止模型并发和常驻 |
| 中文回转写 | 基本完整 | 大量失真 | 日语参考克隆必须有质量门控和回退 |
| 4 块 Whisper 回归 | 6.86s / 447MiB | 本轮未重跑 | 采用核心区 + 重叠上下文 + 文本去重 |
| 30m38.848s Whisper 长负载 | 244.82s / 499MiB | 日语循环合成 | 7 个默认块，7.51×实时，swap 0 |
| 授权参考音三句 Qwen | VCTK ICL: 16.13s / 5.25GiB MLX | JVS speaker embedding: 12.41s / 4.00GiB MLX | TTS 必须独占、串行、短进程 |
| 繁简归一后 CER | 0.3333 / 0.0667 / 0.0000 | 0.0000 / 0.1333 / 0.0000 | 英语 ICL；日语 speaker embedding；均逐句门控 |

首次 Whisper Metal 着色器编译约 44 秒，之后热运行正常；因此安装验证与正式任务计时必须分开。Qwen3-TTS 0.6B Base 8-bit 首次模型下载约 1.9GB，也不计入正常生成时长。

## 3. 总体结构

```text
CLI / 本地控制层
        │
        ▼
Job Orchestrator ─── SQLite 索引 + job.json 状态
        │
        ├── Probe / Extract     FFprobe + FFmpeg
        ├── ASR                 whisper.cpp 子进程
        ├── Transcript Editor   术语表、人工修订、SRT 导入导出
        ├── Translation         可替换适配器
        ├── Voice Reference     VAD、候选片段、授权记录
        ├── TTS                 MLX Audio 一次性子进程
        ├── Alignment           逐句时长约束与静音拼接
        ├── Mix / Render        FFmpeg
        └── QC                  回转写、响度、轨道、抽帧、报告
```

所有模块通过磁盘上的 JSON/WAV/SRT 文件交换数据，不直接共享模型对象。TTS 进程退出是内存回收边界。

## 4. 技术选型

| 层 | v0.1 选型 | 原因 |
|---|---|---|
| 编排器 | Python 3.11 + 标准库为主 | 易维护；与 MLX Audio 兼容 |
| 命令行 | Typer | 子命令清晰，适合新手 |
| 配置校验 | Pydantic | 固化任务数据结构和错误信息 |
| 任务索引 | SQLite | 单机可靠，无需服务；只存元数据 |
| 大型产物 | 普通文件 | 视频/音频不写入数据库 |
| 媒体处理 | FFmpeg/ffprobe 7.x | 已在 ARM64 本机验证 |
| ASR | whisper.cpp small Q5_1 | 181MB；实测约 0.17–0.19 倍实时、RSS < 500MiB |
| ASR 高质量模式 | medium Q5，实验开关 | 8GB 机器不作为默认，必须单独基准测试 |
| TTS 克隆 | MLX Audio + Qwen3-TTS 0.6B Base 8-bit | 英语使用 ICL；日语使用 speaker embedding；显式中文、逐句门控、串行短进程 |
| TTS 安全回退 | macOS 中文系统音色 | 无额外模型内存，优先保证可懂度 |
| 字幕 | SRT 为编辑格式，libass 压制 | 生态成熟，FFmpeg 可直接处理 |
| QC | ffprobe、ebur128、Whisper 回转写、定点抽帧 | 均已在 PoC 验证 |
| 测试 | pytest + 固定 10s/45s 合成样本 | 不依赖私人素材，结果可复现 |

v0.1 不引入 Web 后端。先完成稳定 CLI；若需要图形界面，v0.2 可在同一核心包上增加本地 UI，不能把流水线逻辑复制进 UI。

## 5. 正式流水线

### 5.1 导入与探测

1. 将输入复制或只读引用到任务目录；计算 SHA-256。
2. ffprobe 记录容器、视频/音频轨、帧率、时长、采样率、声道和旋转信息。
3. 提取 `audio/source_48k.wav`，另生成 `audio/asr_16k_mono.wav`。
4. 记录任务开始时磁盘、内存压力和 swap。

### 5.2 转写

1. 使用 multilingual `small Q5_1`，显式指定 `en` 或 `ja`；不依赖自动语言识别作为默认。
2. 输出 Whisper 原始 JSON、SRT 和归一化 `segments.jsonl`。
3. 术语表先做精确替换建议，不静默覆盖原文。
4. 用户确认后的版本写为 `transcript.approved.jsonl`，下游只读取 approved 文件。
5. 超过 5 分钟时串行分块；5 分钟是目标而非硬切点，在附近 15 秒窗口中优先选句间静音中点。
6. 每块保留默认 5 秒左右上下文，合并时用时间重叠和文本前后缀去重，日文去重比较允许阿拉伯数字与汉字数字异形，但不改写原转写。
7. 每块完成后原子写入检查点；恢复时校验音频、模型、语言、分块范围和重叠参数，只复用指纹完全一致的块。

### 5.3 翻译

翻译是独立端口，接口为：

```text
translate(segments, source_lang, target_lang, glossary) -> translated_segments
```

v0.1 必须提供：

- `manual`：导出/导入逐句 TSV 或 JSONL，作为可靠基线；
- `passthrough`：用于测试流水线；
- 可选适配器：本地模型或用户自行配置的 API，核心项目不默认要求付费服务。

翻译模型尚未取得本机性能数据，因此不能成为 v0.1 的强耦合默认组件。任何自动译文都必须进入 `translation.review` 状态，确认后才允许 TTS。

### 5.4 音色参考

1. 每位说话人选择 3–8 秒、无音乐、无重叠、无明显混响的片段。
2. 保存参考音、逐字一致的 `ref_text`、来源时间码、授权类型和创建时间。
3. 没有本人或明确授权时禁用克隆；测试只能使用合成或许可素材并在报告中标记。
4. v0.1 不做自动说话人训练；英语短参考使用 ICL，日语跨语言合成使用 speaker embedding。

### 5.5 逐句 TTS

每句单独生成，不再整段生成：

- 建议目标片段 2–12 秒；超长句按标点拆分；
- 一个 TTS worker，队列并发度固定为 1；
- 每批建议 1 句，最多 3 句后强制退出子进程；
- 每句保存随机种子、模型、参考音哈希、原始时长、目标时长和生成耗时；
- 目标语言必须显式使用模型支持的 `chinese`，禁止使用未知别名或自动语言作为中文交付路径；
- 生成前检查系统内存压力；处于严重压力时暂停并提示关闭应用；
- 禁止 ASR、翻译模型和 TTS 同时驻留。

### 5.6 时长匹配

逐句计算：

```text
tempo = generated_duration / target_slot_duration
```

策略：

- `0.85 ≤ tempo ≤ 1.18`：直接 `atempo` 对齐；
- `0.75 ≤ tempo < 0.85` 或 `1.18 < tempo ≤ 1.30`：标记警告，允许一次重新生成或压缩译文；
- 超出 `0.75–1.30`：不自动强拉伸，进入人工修订；
- 句首句尾保留最少 40–80ms 淡入淡出，按原时间码拼接；
- 最终音轨长度误差不得超过 50ms。

PoC 的整体 `atempo=0.794/0.807` 仅证明技术可行；正式架构必须逐句对齐，否则停顿和口型漂移不可控。

### 5.7 配音质量门控

每句 TTS 完成后进行中文回转写。v0.1 不把同一 ASR 的结果当作绝对质量分，但作为失败拦截器：

1. 使用 OpenCC `t2s` 将繁简字形保守归一，再规范化汉字、数字和标点；不做同音词或语义纠错；
2. 计算字符错误率 CER；
3. `CER ≤ 15%`：通过；
4. `15% < CER ≤ 30%`：自动再生成一次并选择较优结果；
5. `CER > 30%` 或回转写主要为非中文：克隆失败，回退非克隆中文系统音色；
6. 官方 JVS 授权样本使用明确 `chinese` + speaker embedding 后，三句 CER 为 0.0000、0.1333、0.0000；日语来源因此进入该专用路径；
7. speaker embedding 只解决了本组可懂度问题，不取代逐句 CER 门控、系统音色回退或人工音色盲评。

音色相似度在 v0.1 只记录人工评分，不以未经验证的 embedding 阈值自动决策。

人工评分采用离线匿名 A/B：公开包只包含两遍 loudnorm 响度对齐后的参考音、A/B 候选、五分锚点和空白评分表，生成来源映射保存在不共享的私钥中。公开包必须扫描生成来源名和本机绝对路径泄漏。相似度和自然度总均值至少 3.5/5，任一句均值不低于 3.0；可懂度总均值至少 4.0/5，任一句不低于 3.5。至少 3 名独立评价者且每人完成全部试验后才允许出具通过结论；报告同时给出逐句最低分、评价者分歧、配对差和伪影计数。

官方 JVS `sample_jvs001` 授权参考音在 speaker embedding 修复路径下实测为：三句输出共 9.28 秒，生成墙钟 12.41 秒（RTF 1.3373），MLX 峰值约 4.00GiB，三句均通过 CER 门控。这一结果固化“日语 speaker embedding”、“TTS 独占运行”与“逐句回退”三项架构决策。

官方 VCTK 0.92 `p225` 授权参考音实测为：三句输出共 11.76 秒，生成墙钟 16.13 秒（RTF 1.3716），MLX 峰值 5.25GiB，swap 从 1,527.69MB 增至 3,583.94MB；逐句 CER 两句通过、一句回退。因此英语克隆保留为受逐句门控的可选能力，不作任务级整批放行。

### 5.8 混音与封装

- 对配音做两遍 loudnorm，目标 `-16 LUFS`、真峰值不高于 `-1.5 dBFS`；
- 若有授权的干净环境声轨，按配置混入；
- 若只有原始混合音轨，默认不承诺完美消除原声。可选择静音原声或低电平 ducking，并在报告标记；
- v0.1 不默认集成 Demucs 等高内存分离模型；音源分离作为后续可选阶段；
- 输出 H.264 + AAC MP4，保留源帧率与分辨率；
- 同时输出不压制字幕版本和独立 SRT。

### 5.9 字幕与视觉 QC

- 默认最多两行；按字符数主动换行，不依赖 libass 对中文自动断行；
- 字幕位于安全区底部，允许配置 `MarginV`；
- 检测已有硬字幕后，上移或下移中文区域，避免遮挡；
- 抽帧点：5%、25%、50%、75%、95% 以及每个字幕样式变化点；
- 自动生成联系表供人工检查。

### 5.10 与 B 站原声视频翻译的对标边界

[BILIBILI Index 团队的公开技术介绍](https://www.bilibili.com/opus/1097484411804319809) 将原声视频翻译拆为说话人身份、声学空间、多声源融合、时长感知翻译、多说话人切分和音画对齐。LinguaDub 参考这个产品拆分，但不假设可复制其未公开的生产系统。

v0.1 只落地在 M1 8GB 上有实测依据的子集：

- 以逐句时间槽作为翻译长度和 TTS 时长的软约束，不在末端对整段音频强拉伸；
- 保留可授权的说话人特征，并将“可懂度”与“音色/情绪相似度”分别验收；
- 译音、原声/环境声和字幕分轨保存，支持失败句回退与最终轨道检查；
- 以短分句、原子产物和断点恢复提供“准流式”体验，但不宣称直播级实时。

当前日语→中文 TTS 单阶段 RTF 为 1.3373，尚未计入 ASR、翻译、对齐和封装，因此 M1 8GB 的 v0.1 正式架构必须保持离线分句队列。多说话人 diarization、声场重建和唇形同步列为后续能力，不进入 v0.1 默认链路。

## 6. 任务状态与恢复

任务状态机：

```text
created
  → probed
  → transcribed
  → transcript_review
  → translated
  → translation_review
  → voiced
  → aligned
  → rendered
  → qc_passed | qc_failed
  → cancelled ──清除取消标记后恢复到取消前状态
```

每个阶段：

- 输入哈希相同且产物完整时直接复用；
- 写入临时文件，成功后原子改名；
- 失败只标记当前阶段，不删除上游结果；
- 日志记录命令、版本、耗时、退出码、RSS/MLX 峰值、内存压力和 swap；
- 重试不覆盖前一次阶段记录，已完成、失败或取消尝试转入 `stage_history`；
- 支持 `resume`、`rerun --stage` 和 `clean --generated-only`。
- 每个长运行子进程轮询任务取消标记，取消时终止整个子进程组；默认保留 8GiB 磁盘余量并限制单任务 50GiB。

SQLite 只负责列出任务、状态和产物路径。每个任务目录中的 `job.json` 是可移植的事实来源。

## 7. 数据目录

```text
LinguaDub/
├── pyproject.toml
├── src/linguadub/
│   ├── cli.py
│   ├── orchestrator.py
│   ├── domain/
│   │   ├── job.py
│   │   ├── segment.py
│   │   └── qc.py
│   ├── stages/
│   │   ├── probe.py
│   │   ├── extract.py
│   │   ├── transcribe.py
│   │   ├── translate.py
│   │   ├── voice_reference.py
│   │   ├── synthesize.py
│   │   ├── align.py
│   │   ├── render.py
│   │   └── quality_control.py
│   ├── adapters/
│   │   ├── ffmpeg.py
│   │   ├── whisper_cpp.py
│   │   ├── mlx_audio.py
│   │   ├── macos_say.py
│   │   └── translation/
│   └── resources/
├── tests/
├── tools/                 # 项目内二进制，不写系统目录
├── models/                # 模型清单与校验，不提交权重
└── jobs/
    └── <job-id>/
        ├── job.json
        ├── source/
        ├── audio/
        ├── transcript/
        ├── translation/
        ├── voice/
        ├── aligned/
        ├── render/
        ├── qc/
        └── logs/
```

## 8. 核心数据契约

每个 `Segment` 至少包含：

```json
{
  "id": "seg-0001",
  "start_ms": 0,
  "end_ms": 3600,
  "speaker": "spk-01",
  "source_lang": "en",
  "source_text_raw": "...",
  "source_text_approved": "...",
  "zh_text_draft": "...",
  "zh_text_approved": "...",
  "tts_backend": "qwen3_base_8bit",
  "tts_attempt": 1,
  "generated_ms": 3020,
  "tempo": 0.8389,
  "cer": 0.08,
  "status": "qc_passed"
}
```

禁止仅用 SRT 作为内部唯一事实来源；SRT 不足以保存 speaker、版本、质量和生成参数。

## 9. CLI 定稿

```text
linguadub doctor
linguadub init <video>
linguadub transcribe <job>
linguadub export-review <job> --stage transcript|translation
linguadub import-review <job> <file>
linguadub select-voice <job> --speaker spk-01 --start ... --end ...
linguadub synthesize <job>
linguadub align <job>
linguadub render <job>
linguadub qc <job>
linguadub run <job> --until translation_review
linguadub resume <job>
linguadub cancel <job>
linguadub resume <job> --clear-cancel
linguadub report <job>
linguadub status <job>
linguadub voice-eval-create <spec.json> <evaluation-dir>
linguadub voice-eval-score <evaluation-dir> --scorecard <completed.tsv>
```

`doctor` 必须在首个任务前检查架构、磁盘、FFmpeg/ffprobe、Whisper 二进制与模型哈希、Python/MLX 版本、可用内存和一次 3 秒烟雾测试。

## 10. v0.1 验收标准

### 功能

- 英文和日文视频均可产生带时间码的转写和中文字幕；
- 任一阶段失败后可从该阶段恢复；
- 可人工修订转写和译文，且修订不会被后续自动覆盖；
- 可选择克隆音色，也可自动/手动回退系统中文音色；
- 输出视频、SRT、逐句 JSONL、日志和 QC 报告。

### 性能与资源

- M1 8GB 上 ASR 峰值 RSS < 700MiB；
- TTS 并发固定为 1，禁止模型并存；
- 30–60 秒测试视频全流程可完成，不因内存压力崩溃；
- TTS 正常生成速度目标不差于 1.5× 实时；
- 磁盘空间不足 8GB 时拒绝开始新任务并提示清理。

### 质量

- 最终音画总时长误差 ≤ 50ms；
- 逐句时间槽误差 ≤ 80ms；
- 中文配音目标约 -16 LUFS，真峰值 ≤ -1.5 dBFS；
- 中文字幕不超出安全区、不超过两行；
- 克隆配音 CER > 30% 时不得自动标记成功；
- 自动 QC 通过后仍保留人工试听/抽帧确认步骤。

## 11. 开发顺序

1. 建立项目骨架、数据契约、任务状态机和 `doctor`。
2. 完成 probe/extract/Whisper/SRT，先交付“转写 + 中文字幕”闭环。
3. 完成人工翻译审校导入导出。
4. 完成逐句 TTS worker、系统音色回退和内存保护。
5. 完成逐句对齐、响度、封装。
6. 完成回转写门控、抽帧和报告。
7. 用固定英/日合成样本做回归，再用明确授权的真实样本做人工验收。

## 12. 明确不进入 v0.1 的内容

- 多机、云端队列、微服务；
- 实时翻译或直播配音；
- 多模型并行推理；
- 默认集成付费翻译 API；
- 自动发布 GitHub 或上传素材；
- 未经授权的真实人物音色克隆；
- 复杂自动说话人分离和高内存人声分离；
- 将日语参考生成成功直接视为中文配音成功。

以上边界确保 v0.1 首先成为可复现、可恢复、可审校、不会静默交付坏音频的本地工具，而不是一次性演示脚本。
