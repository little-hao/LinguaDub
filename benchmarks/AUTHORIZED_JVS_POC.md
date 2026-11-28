# JVS 授权参考音跨语言合成 PoC

日期：2026-11-28  
设备：MacBook Air M1 (2020)，8GB 统一内存  
模型：`mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit`  
使用范围：JVS 官方 `sample_jvs001`，仅本机个人/非商业 PoC，不再分发源音频。

原始参考音和三个克隆 WAV 均保存在被忽略的 `local-data/authorized-voices/jvs/` 下；`benchmarks/` 只保留无音频的配置、哈希、回转写和统计结果。

## 参考音

- 本地参考片段 7.577542 秒，24kHz、单声道、PCM 16-bit。
- SHA-256：`e2962f1bfc6c3b86118b22255802a9f2cb733de3bafafdca8e9f516e67fdc11a`。
- Whisper small Q5_1 回转写的日文 CER 为 0.1714（6/35），误差主要是日语同音汉字。精确参考文本仍使用语料所配原文，不用 ASR 假设文本。

## 初始 ICL 基线性能

- 三句中文输出共 11.92 秒，墙钟 17.42 秒。
- RTF 1.4614，即生成速度约 0.6843x 实时。
- MLX 峰值 5,709,746,061 bytes，约 5.32GiB。
- 进程 peak memory footprint 5,931,751,616 bytes，约 5.52GiB。
- `/usr/bin/time` 峰值 RSS 677,740,544 bytes；该数字不包含全部 MLX/统一内存，不可单独作为内存上限。
- swap 从 34.12MB 升到 2,898.88MB，8GB 机型存在明显换页压力。

## 初始 ICL 基线可懂度门控

| ID | 目标中文 | Whisper 回转写 | CER | 判定 |
|---|---|---|---:|---|
| jvs-batch-01 | 欢迎进行批处理测试。 | 歡迎新駒旅遊，謝謝！ | 0.7778 | 失败 |
| jvs-batch-02 | 模型在同一进程内继续生成第二句。 | Mokei dai oi-chin chounai kyoujuku seisei dainiku | 2.8000 | 失败 |
| jvs-batch-03 | 第三句完成后进程退出并释放内存。 | 第3区感情报 人潮体室批识砂坊ナイスン | 0.9333 | 失败 |

以 OpenCC `t2s` 先做繁简字形归一后，三句仍全部超过 `CER > 0.30` 的硬失败线。因此 v0.1 必须触发系统中文音色回退，不得把这组 Qwen 输出交付。

## 响度

| ID | 时长 | 集成响度 | 真峰值 |
|---|---:|---:|---:|
| jvs-batch-01 | 3.04s | -22.86 LUFS | -5.49 dBTP |
| jvs-batch-02 | 4.32s | -26.93 LUFS | -12.25 dBTP |
| jvs-batch-03 | 4.56s | -26.44 LUFS | -7.15 dBTP |

## 问题定位与修复实验

初始 worker 传入 `lang_code="zh"`，但本机 MLX Audio 0.6.8 的 Qwen3-TTS 配置只识别 `chinese`。无效的 `zh` 会静默退回自动语言模式，日语参考音因而容易将中文目标带偏为日语式发音。

受控对照分两步：

1. 只将目标语言改为模型支持的 `chinese`，保持 ICL 参考文本/参考编码；
2. 显式 `chinese` 不足时，改用 Qwen 官方定义的 speaker-embedding-only 路径，保留说话人向量，但不将日语参考文本和语音编码作为 ICL 前缀。

| 路径 | 第 1 句 CER | 第 2 句 CER | 第 3 句 CER | 通过数 |
|---|---:|---:|---:|---:|
| 无效 `zh` + ICL | 0.7778 | 2.8000 | 0.9333 | 0/3 |
| 明确 `chinese` + ICL | 1.3333 | 0.6667 | 0.8000 | 0/3 |
| 明确 `chinese` + speaker embedding | 0.0000 | 0.1333 | 0.0000 | 3/3 |

speaker embedding 修复路径使用固定种子 `20261128`：

- 三句输出共 9.28 秒，墙钟 12.41 秒，RTF 1.3373（约 0.7478x 实时）；
- MLX 峰值 4,300,039,881 bytes，比明确中文 ICL 路径的 5,642,375,365 bytes 低约 23.8%；
- 第 1/3 句归一化后完全一致；第 2 句只将“模型”回转写为“摩卡”，CER 0.1333；
- 三句均通过 `CER ≤ 0.30` 交付门槛，但原始响度为 -29.48 至 -26.15 LUFS，下游仍必须做两遍 loudnorm。

## v0.1 结论

1. 日语→中文必须显式使用 `chinese`，禁止依赖自动语言判断。
2. 日语参考默认使用 speaker embedding 克隆模式；英语参考保留 ICL 模式。
3. 克隆模式的变更不取代质量门控：仍按句做中文回转写，`CER > 0.30` 立即回退系统中文音色。
4. 三句可懂度已解决，但音色相似度和自然度仍需至少 3 名评价者盲评，不能用 CER 代替。
5. 本机测得 TTS 仍慢于实时，v0.1 定位为分句离线/准流式处理，不宣称实时转换。

详细机读结果见 `result-explicit-chinese.json` 与 `result-speaker-embedding.json`。
