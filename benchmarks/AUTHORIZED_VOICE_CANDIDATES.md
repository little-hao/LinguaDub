# 网络授权音色候选（待用户确认）

检索日期：2026-11-28。尚未下载或用于音色克隆。

## 推荐组合

### 英语：VCTK 0.92

- 官方来源：University of Edinburgh DataShare。
- 官方标题明确为 Voice Cloning Toolkit corpus；页面说明用于语音合成、多说话人 TTS 和波形建模。
- 许可：CC BY 4.0，使用时必须保留归属。
- 代价：官方压缩包约 10.94GB，完整下载较大。
- 候选用法：下载后只选一名说话人的 3–8 秒干净片段，记录 speaker ID、DOI、CC BY 4.0 归属和源文本。

### 日语：JVS sample_jvs001

- 官方来源：University of Tokyo / Takamichi Lab 项目页。
- 数据集专为语音合成、voice conversion 和多说话人建模构建。
- 音频条款：允许学术研究、非商业研究和个人使用；禁止再分发整个语料库。
- 当前 LinguaDub 本地 PoC 可按“个人/非商业”边界使用；不将源音频加入 Git 或共享的盲评包。
- 候选用法：仅下载官方 `sample_jvs001`，先查看其内文本和可用干净片段。

## 备选，不建议默认使用

- Mozilla Common Voice：贡献和数据集以 CC0 提供，但官方用途重点是 ASR，没有像 VCTK/JVS 一样明确描述为音色克隆或语音合成语料；本项目不默认使用。
- LibriVox：官方称录音在美国属公共领域，允许剪辑、混音和商用；但音色克隆与司法辖区的人格/声音权仍有额外风险，仅作备选。

## 等待的用户决定

是否批准：

1. 英语使用 VCTK 0.92（需下载约 10.94GB）；
2. 日语仅使用 JVS 官方 `sample_jvs001`，限本地个人/非商业 PoC，不再分发源音频。
