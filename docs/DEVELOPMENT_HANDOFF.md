# LinguaDub v0.1 换机开发交接

## 当前结论

LinguaDub v0.1 初版 Demo 已完成，适合在另一台 Apple Silicon Mac 上继续开发。核心架构为本地模块化单体，FFmpeg、whisper.cpp 和 MLX Audio 均以短生命周期子进程运行，不要求服务器、Docker 或付费 API。

已验证范围：

- 英语、日语显式语言转写与人工审校导入；
- 转写 TSV 人工说话人标注、翻译阶段路由锁定及旧版 TSV 兼容；
- 中文 Qwen 跨语言音色合成和系统音色回退；
- 逐句 CER 门控、重试策略和安全时间轴对齐；
- 按句段说话人路由授权参考音，分说话人串行分批与独立回退；
- 软字幕、硬字幕、响度、真峰值、时长和五点抽帧 QC；
- 任务取消、恢复、分块检查点、磁盘与内存保护；
- 120 项测试和 Ruff 静态检查；
- 仅回环监听、令牌保护的本地任务看板、审校入口、授权音色参考、配音回退摘要和下一步提示；
- VCTK 英语与 JVS 日语授权短样本的真实本地 UI 端到端验收。

未完成但不阻塞初版：

- 至少 3 名独立评价者的正式音色结论；
- 非循环长对话验收、自动说话人分离和真实授权字幕的扩大翻译评测。

## 新环境初始化

要求 macOS、Apple Silicon、Python 3.11 或更高版本以及 `uv`。

```bash
git clone git@github.com:little-hao/LinguaDub.git
cd LinguaDub
uv sync --frozen --extra dev
uv run ruff check src tests
uv run pytest -q
uv build
```

本机验证版本为 Python 3.11、uv 0.13.10、FFmpeg 7.0、whisper.cpp 1.9.6-dev、MLX 0.32.5 和 MLX Audio 0.6.8。FFmpeg、whisper.cpp、Whisper 模型和 MLX Audio 不由主项目虚拟环境自动安装；这是为了避免升级主应用依赖时同时破坏模型环境。

## 外部工具配置

在当前终端设置实际路径，不修改全局 shell 配置：

```bash
export LINGUADUB_FFMPEG=/absolute/path/to/ffmpeg
export LINGUADUB_FFPROBE=/absolute/path/to/ffprobe
export LINGUADUB_WHISPER=/absolute/path/to/whisper-cli
export LINGUADUB_WHISPER_MODEL=/absolute/path/to/ggml-small-q5_1.bin
export LINGUADUB_MLX_TTS=/absolute/path/to/mlx_audio.tts.generate
export LINGUADUB_QWEN_MODEL=mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit
export LINGUADUB_TRANSLATION_BASE_URL=http://127.0.0.1:1234
export LINGUADUB_TRANSLATION_MODEL=/absolute/path/or/local-model-name
export LINGUADUB_TRANSLATION_DISABLE_THINKING=true  # 仅用于支持 /no_think 的模型
export LINGUADUB_TRANSLATION_REFINE=false
export LINGUADUB_TRANSLATION_CHARS_PER_SECOND=4.2
```

若模型已下载到自定义缓存，可在运行 Qwen 前设置：

```bash
export HF_HOME=/absolute/path/to/huggingface-cache
export HF_HUB_OFFLINE=1
```

首次换机不应启用 `HF_HUB_OFFLINE=1`，应先按模型上游许可和安装说明完成缓存。不要提交模型权重或缓存目录。

启动 UI 时必须让 `HF_HOME` 指向包含完整权重的已验证缓存。`doctor` 当前只确认 MLX 入口和模型配置，不会验证远端模型 ID 对应快照是否包含全部权重；不完整缓存会触发安全回退，页面将显示脱敏后的 `qwen_error`。

## 最小验证流程

```bash
uv run linguadub doctor
uv run linguadub init /absolute/path/to/authorized-video.mp4 --language en
uv run linguadub probe <job-id>
uv run linguadub extract <job-id>
uv run linguadub transcribe <job-id>
uv run linguadub ui
```

本地 UI 默认监听 `127.0.0.1:8765`，不允许绑定 `0.0.0.0` 或局域网地址。所有 API 要求随机会话令牌，写操作额外校验本地 Origin；后台执行器固定为单 worker，符合 M1 8GB 串行模型策略。新建任务只记录本机绝对路径、大小和 SHA-256，不复制视频。音色参考截取也进入该单 worker，仅接受 3–8 秒、合法说话人标识和明确授权枚举；参考 WAV 作为任务登记产物试听，详情 API 不返回绝对路径。配音结果摘要会列出实际后端、Qwen 通过数、系统音色回退数、CER 和脱敏原因；`qc_passed` 不能单独证明全部句段均由 Qwen 生成。媒体端点只接受任务登记键，除源文件外必须位于任务目录中，并支持单段 HTTP Range。取消标记可在 UI 中单独清除，恢复前状态但不自动执行。不要通过反向代理、端口映射或公网隧道暴露该界面。

VCTK 英语和 JVS 日语授权短样本已通过 UI 完成创建、审校、参考音截取、Qwen 合成、对齐、封装和 QC。最终英语 CER 0.0000、MLX 峰值 4.49GiB，日语 CER 0.0400、MLX 峰值 4.28GiB，均无系统音色回退；这只是单说话人短样本客观验收，不是正式主观音色结论。详见 `benchmarks/LOCAL_UI_AUTHORIZED_ACCEPTANCE.md`。

转写和翻译必须通过 `export-review` / `import-review` 明确确认。音色参考只能使用本人、明确授权、许可材料或合成材料。不得把私人视频、音色、`jobs/`、`local-data/`、评分私钥或模型上传到 GitHub。

自动翻译适配器默认关闭。`translate --backend local-openai` 只允许显式配置的本机回环 OpenAI-compatible 服务，生成的是草稿，不会越过人工翻译批准门。模拟服务测试只证明接口和安全边界可用；在指定本地模型完成真实英/日到中文评测前，不得宣称翻译质量或 M1 性能已验证。

翻译候选正式比较使用 `translation-eval-create` 创建匿名离线包，再用 `translation-eval-score` 汇总至少三名评价者。规格必须为每条试验提供源语音和两条候选中文音频；日语材料必须包含假名。公开包不得包含 `private_key.json`，也不得在 `material_note` 泄露候选名称。评分结论只用于模型选型，不替代逐任务人工译文批准。

二次翻译改写为实验能力，默认关闭。启用时首稿写入 `translation.initial.jsonl`，最终草稿经保守选择器择优，人工批准文件不受影响。12句PoC只有1处改写被采用，不能据此启用默认二次调用；详见 `benchmarks/TRANSLATION_REFINEMENT_POC.md`。

公开合成语音评测包位于 `docs/translation-evaluation/`，GitHub Pages 地址为 <https://little-hao.github.io/LinguaDub/translation-evaluation/>。公开前必须扫描候选名称、私钥、本机路径和授权范围；更新页面时不得复制评测目录外层的解盲私钥。

多说话人任务应在转写审校 TSV 中填写 `speaker`。标识限 1～64 个字符，只允许字母、数字、点、下划线和连字符；翻译审校中不得改变已批准的标识。

## 数据与 Git 边界

应提交：

- `src/`、`tests/`、`scripts/`；
- `README.md`、架构、开发状态和脱敏后的 Markdown/JSON 报告；
- `pyproject.toml`、`uv.lock`、GitHub Actions。

不得提交：

- `jobs/`、`local-data/`、`jobs.sqlite3`；
- 视频、音频、模型权重、Hugging Face 缓存；
- 盲评 `private_key.json`、评价者原始文件；
- 包含用户名、本机绝对路径或私有素材位置的请求、ASR JSON 和日志。

## 继续开发顺序

1. 增加至少 3 名独立评价者，复核当前采样策略。
2. 使用非循环长对话做语义、说话人标注、节奏和字幕验收。
3. 优先对同一 JVS 说话人的多个 5～15 秒参考片段做 A/B，再决定是否下载更大日语语料。
4. 使用真实授权字幕扩大 `Qwen3-1.7B-4bit` 英/日到中文评测，并增加至少两名评价者；当前只定位为可选草稿后端。
5. 保持 `manual` 默认，在扩大评测达到门槛后再决定是否更改默认模型。
6. 使用真实授权的非循环多说话人长视频，扩大本地 UI 的说话人路由、节奏、恢复和字幕验收。
