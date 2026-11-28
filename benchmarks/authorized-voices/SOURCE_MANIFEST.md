# 授权音色本地 PoC 来源清单

用户确认日期：2026-11-28  
使用范围：仅本机 LinguaDub PoC，不上传、不发布、不将原始音频放入公开盲评包。

## VCTK 0.92（英语）

- 出版者：University of Edinburgh, Centre for Speech Technology Research。
- DOI：https://doi.org/10.7488/ds/2645
- 官方页：https://datashare.ed.ac.uk/items/30e7453c-9ea8-48b4-8e18-f96d0dc62928/full
- 官方压缩包：https://datashare.ed.ac.uk/bitstreams/535f4286-e54c-4038-838c-a02285e32cb2/download
- 许可：Creative Commons Attribution 4.0 International。
- 官方 MD5：`8a6ba2946b36fcbef0212cad601f4bfa`。
- 归属：Yamagishi, Junichi; Veaux, Christophe; MacDonald, Kirsten. (2019). CSTR VCTK Corpus: English Multi-speaker Corpus for CSTR Voice Cloning Toolkit (version 0.92), University of Edinburgh. https://doi.org/10.7488/ds/2645
- 本地目标：`local-data/authorized-voices/vctk/VCTK-Corpus-0.92.zip`。
- 可恢复下载器：`scripts/download_vctk_092.sh`；固定使用官方 bitstream，按字节区间续传，只有总字节数与官方 MD5 同时通过后才生成正式 ZIP。
- 已验证本地压缩包：11,747,302,977 bytes，MD5 `8a6ba2946b36fcbef0212cad601f4bfa`，与官方值一致。
- 参考说话人：`p225`，23 岁，女，English / Southern England（来自包内 `speaker-info.txt`）。
- 原始候选：`wav48_silence_trimmed/p225/p225_358_mic1.flac`，3.923042 秒，SHA-256 `126ead7400fc6301731f4b50f22f9b758e3d3b99a2d57e99fdcc39255a70a716`。
- 配套原文：`The commitment was not long, and it was worth the risk.`；Whisper small Q5_1 英语显式语言回转写完全一致。
- 本地参考音：`local-data/authorized-voices/vctk/reference_p225_358.wav`，24kHz、单声道、PCM 16-bit，188,384 bytes。
- 参考音 SHA-256：`080403e0149b42eab5292f258af810191d1ec6d42a8770dc55d94decf204032c`。
- 音量测量：约 -24.40 LUFS，真峰值约 -5.83 dBTP；未做参考音色美化或响度改写。

## JVS sample_jvs001（日语）

- 发布者：Shinnosuke Takamichi / Takamichi Lab。
- 官方页：https://sites.google.com/site/shinnosuketakamichi/research-topics/jvs_corpus
- 官方 sample_jvs001：https://drive.google.com/file/d/142aj-qFJOhoteWKqgRzvNoq02JbZIsaG/view?usp=sharing
- 音频条款：仅学术研究、非商业研究或个人使用；语料音频不允许再分发。
- 论文：Shinnosuke Takamichi et al., "JVS corpus: free Japanese multi-speaker voice corpus," arXiv:1908.06248.
- 本地目标：`local-data/authorized-voices/jvs/jvs001_VOICEACTRESS100_001.wav`。
- 已下载原始样本：413,854 bytes，SHA-256 `ad812d499e23ff37929402915cdf8d3034b6bc602b8471bb6a504d5432c19869`。
- 本地参考片段：`local-data/authorized-voices/jvs/reference_jvs001.wav`，原样本 0.507250–8.084792 s，实际时长 7.577542 s。
- 参考片段格式：PCM signed 16-bit little-endian，24 kHz，单声道，363,800 bytes。
- 参考片段 SHA-256：`e2962f1bfc6c3b86118b22255802a9f2cb733de3bafafdca8e9f516e67fdc11a`。
- 参考文本：`また、東寺のように、五大明王と呼ばれる、主要な明王の中央に配されることも多い。`
- 音量测量：约 -24.71 LUFS，真峰值约 -8.41 dBTP（未做参考音色美化或响度改写）。

### JVS 参考片段可复现命令

```bash
FFMPEG=/path/to/ffmpeg
FFPROBE=/path/to/ffprobe
"$FFMPEG" -hide_banner -loglevel error -y \
  -ss 0.507250 -t 7.577542 \
  -i local-data/authorized-voices/jvs/jvs001_VOICEACTRESS100_001.wav \
  -ar 24000 -ac 1 -c:a pcm_s16le \
  local-data/authorized-voices/jvs/reference_jvs001.wav
"$FFPROBE" -v error \
  -show_entries format=duration,size:stream=codec_name,sample_rate,channels,bits_per_sample \
  -of json local-data/authorized-voices/jvs/reference_jvs001.wav
shasum -a 256 local-data/authorized-voices/jvs/*.wav
```

## 隔离规则

- `local-data/` 已加入 `.gitignore`。
- 对外只输出许可、哈希、评分统计和本地产物路径，不输出原始语料音频。
- VCTK 衍生结果如被分享，必须保留 CC BY 4.0 归属；本轮不分享。
- JVS 只用于本机个人/非商业 PoC，不分享源音频或可逆恢包。
