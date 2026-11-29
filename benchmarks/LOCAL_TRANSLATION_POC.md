# Qwen3 1.7B 4-bit 本地翻译 PoC

## 结论

`mlx-community/Qwen3-1.7B-4bit` 可在 MacBook Air M1 8GB 上作为 LinguaDub v0.1 的可选本地翻译草稿模型。12 句合成英日测试全部返回结构正确、可理解的中文，现有 `local-openai` 适配器真实集成通过。

该模型暂不应自动批准译文：日语出现“十二个字幕”和“请请人确认”等自然度问题；英文也存在“原音频在第一轨”等压缩表达。正式流程继续强制人工审校。

## 环境与固定版本

- 设备：MacBook Air M1 2020，8GB 统一内存；
- 系统：macOS 15.7.7；
- Python：3.11.18，独立环境位于 Git 忽略的 `local-data/translation-poc/.venv`；
- MLX-LM：0.32.2；
- MLX：0.32.5；
- 模型：`mlx-community/Qwen3-1.7B-4bit`；
- 模型提交：`3b1b1768f8f8cf8351c712464f906e86c2b8269e`；
- 权重大小：968,080,210 bytes；
- 权重 SHA-256：`0e86d9677e519323849eac1bc272caae88567a481ff188c431f70be543d9995f`；
- 服务：`mlx_lm.server`，仅监听 `127.0.0.1:18080`，离线模式；
- 测试时间：2026-11-29（Asia/Shanghai）。

模型、虚拟环境、原始响应和任务目录未提交到 Git。

## 思考模式对比

Qwen3 默认启用思考。相同两句日语批量请求的观察结果：

| 模式 | 墙钟时间 | completion tokens | 结果 |
|---|---:|---:|---|
| 默认思考 | 约 23.9 秒 | 574 | JSON 正确，但大量 tokens 用于推理 |
| 用户消息追加 `/no_think` | 2.59 秒 | 61 | JSON 正确 |

因此新增 `LINGUADUB_TRANSLATION_DISABLE_THINKING=true`。该开关默认关闭，只应为明确支持 `/no_think` 的模型启用。

## 12 句批量结果

测试集为仓库中的 [`translation_cases.json`](translation_cases.json)，包含 6 句英语和 6 句日语；日语同时记录假名。所有文本均为合成测试句，不含私有素材。

| 语言 | 句数 | 墙钟时间 | prompt tokens | completion tokens | 单参考 CER | 字符串术语通过率 |
|---|---:|---:|---:|---:|---:|---:|
| 英语→中文 | 6 | 7.2568 秒 | 303 | 139 | 0.3432 | 2/6 |
| 日语→中文 | 6 | 6.2908 秒 | 307 | 118 | 0.2789 | 3/6 |

单参考 CER 与字符串术语命中不能直接代表翻译错误。例如“3:30”和“三点半”、“审核”和“审校”语义相近，但会被计为差异。因此这些数字只用于检测输出漂移，不能作为自动质量门。

本轮单人逐句复核采用 1～5 分：5 为准确/自然，1 为不可用。结果如下：

| 语言 | 语义准确度均分 | 中文自然度均分 | 明显问题 |
|---|---:|---:|---|
| 英语→中文 | 4.67 | 4.17 | 个别表达过度压缩或略显生硬 |
| 日语→中文 | 4.50 | 4.00 | 量词错误、一次重复“请” |

这是一次单人小样本评价，不是统计意义上的正式质量结论。

## 资源与真实集成

- 服务整个生命周期 `/usr/bin/time -l` 最大 RSS：2,283,487,232 bytes，约 2.13GiB；
- `peak memory footprint`：2,713,000,192 bytes，约 2.53GiB；
- 基准脚本按 `ps` 高频采样的服务峰值 RSS：1,028,292,608 bytes，约 981MiB；
- 12 句批量运行期间 swap：2,774.75MB → 2,774.75MB；
- 随后的 LinguaDub 两句真实集成阶段：4.5045 秒；
- 集成阶段系统级 swap：约 2,774.75MB → 3,198.50MB；
- 服务退出后系统内存空闲率恢复到约 57%。

`ps` RSS 没有完整反映 MLX/Metal 内存，因此正式记录采用 `/usr/bin/time` 口径。swap 是系统级指标，增量可能包含其他进程，不能全部归因于翻译模型。

真实集成输出：

```text
seg-0001  今天天气不错。
seg-0002  下一辆列车将在三点半到达。
status    translation_review
```

结果证明翻译草稿、阶段记录、资源快照和人工批准门均正常。

## 可复现命令

```bash
uv venv local-data/translation-poc/.venv --python 3.11
uv pip install --python local-data/translation-poc/.venv/bin/python mlx-lm fastapi uvicorn huggingface-hub

HF_HUB_DISABLE_XET=1 local-data/translation-poc/.venv/bin/hf download \
  mlx-community/Qwen3-1.7B-4bit \
  --revision 3b1b1768f8f8cf8351c712464f906e86c2b8269e \
  --local-dir local-data/translation-poc/models/Qwen3-1.7B-4bit

HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  local-data/translation-poc/.venv/bin/mlx_lm.server \
  --model local-data/translation-poc/models/Qwen3-1.7B-4bit \
  --host 127.0.0.1 --port 18080 --max-tokens 1024

uv run python scripts/benchmark_translation.py \
  --model local-data/translation-poc/models/Qwen3-1.7B-4bit \
  --server-pid <server-pid> \
  --output local-data/translation-poc/results/qwen3-1.7b-4bit.json
```

## v0.1 决策

1. 保留 `manual` 为默认翻译后端；
2. `Qwen3-1.7B-4bit + MLX-LM` 作为首个已验证的可选本地草稿后端；
3. 在 M1 8GB 上与 Whisper、Qwen3-TTS 串行运行，翻译完成后关闭服务再进行 TTS；
4. 保留人工翻译批准门，不依据 CER 或术语字符串自动批准；
5. 下一步扩大到真实授权字幕，并增加至少两名评价者复核准确度和自然度。
