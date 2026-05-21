# 抖音视频真实文案提取工具

当前版本：`0.2.0`

从抖音账号批量提取视频的真实文案，并输出 CSV / Markdown 报告。工具同时支持两类视频：

- **口播视频**：下载视频、抽取音频、调用 ASR 识别真实口播文案。
- **文字钉视频**：当 ASR 无效时抽取关键帧，调用视觉模型识别画面上方或中上部的固定大字文案。

旧版 `douyin_caption_extractor.py` 仍保留，用于只导出标题/描述；新版真实文案提取入口为 `probe_text_pin.py`。

## 环境要求

- Python 3.9+
- 可用的抖音登录 Cookie
- SiliconFlow API Key
- ffmpeg（系统安装或 `imageio-ffmpeg` 提供的二进制）

安装依赖：

```bash
pip install -r requirements.txt
```

## 凭证规则

不要把 Cookie 或 API Key 写入代码、日志、CSV、Markdown，也不要提交到 Git。

脚本只从环境变量读取：

```bash
export DOUYIN_COOKIE="你的抖音 Cookie"
export SILICONFLOW_API_KEY="你的 SiliconFlow API Key"
```

## 快速运行

按账号批量提取：

```bash
python3 probe_text_pin.py \
  --sec-uid "MS4wLjABAAAA..." \
  --max-count 50 \
  --output-dir "临时问题反馈/probe_text_pin" \
  --resume \
  --detail-sleep 2 \
  --max-consecutive-failures 5
```

只跑指定视频：

```bash
python3 probe_text_pin.py \
  --aweme-ids "7641812697029964002,7641811371705016483" \
  --output-dir "临时问题反馈/probe_text_pin" \
  --resume
```

先筛选候选列表，不下载视频：

```bash
python3 probe_text_pin.py \
  --sec-uid "MS4wLjABAAAA..." \
  --max-count 1200 \
  --min-likes 1000 \
  --min-date 2025-05-01 \
  --list-only \
  --output-dir "临时问题反馈/probe_text_pin_top30"
```

## 输出字段

`summary.csv` 包含：

| 字段 | 说明 |
|------|------|
| `aweme_id` | 视频 ID |
| `desc` | 标题/描述 |
| `create_time` | 发布时间 |
| `duration_sec` | 视频时长 |
| `digg_count` | 点赞数 |
| `video_type` | `口播视频`、`文字钉视频`、`疑似无文案`、`需人工复核` |
| `script_text` | 最终可用真实文案 |
| `script_source` | `asr`、`text_pin_ocr`、`none` |
| `asr_text` | ASR 原始文本 |
| `text_pin_text` | 文字钉 OCR 文本 |
| `asr_status` | ASR 状态 |
| `ocr_status` | OCR 状态 |
| `error` | 单条异常信息 |

## 处理逻辑

1. 获取账号视频列表。
2. 对每条视频获取详情和播放地址。
3. 下载视频到输出目录下的临时媒体目录。
4. 抽取 16kHz 单声道 WAV 音频。
5. 调用 SiliconFlow ASR 模型 `FunAudioLLM/SenseVoiceSmall`。
6. 若 ASR 文本像连续商品口播，标记为 `口播视频`。
7. 若 ASR 无效，抽取 0.5s、1.0s、2.0s 关键帧。
8. 调用 SiliconFlow 视觉模型 `Qwen/Qwen3-VL-8B-Instruct` 识别文字钉。
9. 若 OCR 多帧结果一致，标记为 `文字钉视频`。
10. 单条失败不会中断批量任务；连续失败达到阈值会自动暂停。

## 注意事项

- 不要把 `aweme_detail.caption` 当字幕；它通常等于标题/描述。
- 抖音详情接口未稳定提供真实字幕字段，当前工具不走“接口字幕字段”路线。
- 长任务务必使用 `--resume`，脚本会增量写入 CSV。
- 默认处理后删除 mp4 / wav / 截图；需要排查时再使用 `--keep-media`。
- `临时问题反馈/`、`logs/`、CSV/XLSX、媒体文件默认不纳入 Git。
