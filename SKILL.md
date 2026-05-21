---
name: douyin-real-script-extractor
description: 抖音视频真实文案提取。支持口播视频 ASR 和文字钉视频 OCR/VLM，输出 CSV/Markdown。
---

# 抖音视频真实文案提取工具

## 触发条件

当用户需要：

- 批量提取某个抖音账号的视频真实文案
- 区分口播视频和文字钉视频
- 按点赞数、发布时间筛选视频
- 输出可导入 Excel 的完整脚本文案 CSV

## 核心入口

新版真实文案提取使用：

```bash
python3 probe_text_pin.py
```

旧版标题/描述导出仍保留：

```bash
python3 douyin_caption_extractor.py
```

## 凭证规则

只从环境变量读取：

- `DOUYIN_COOKIE`
- `SILICONFLOW_API_KEY`

不要把 Cookie / API Key 写入代码、日志、CSV、Markdown，也不要提交到 Git。

## 常用命令

先拉候选列表：

```bash
python3 probe_text_pin.py \
  --sec-uid "MS4wLjABAAAA..." \
  --max-count 1200 \
  --min-likes 1000 \
  --min-date 2025-05-01 \
  --list-only \
  --output-dir "临时问题反馈/probe_text_pin_top30"
```

正式提取：

```bash
python3 probe_text_pin.py \
  --sec-uid "MS4wLjABAAAA..." \
  --max-count 1200 \
  --min-likes 1000 \
  --min-date 2025-05-01 \
  --output-dir "临时问题反馈/probe_text_pin_top30" \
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

## 输出

主要产物：

- `summary.csv`
- `summary.md`

主要字段：

- `aweme_id`
- `desc`
- `create_time`
- `duration_sec`
- `digg_count`
- `video_type`
- `script_text`
- `script_source`
- `asr_text`
- `text_pin_text`
- `asr_status`
- `ocr_status`
- `error`

## 注意事项

- 不要把 `aweme_detail.caption` 当字幕，它通常只是标题/描述。
- 当前工具不走抖音详情接口字幕字段路线。
- 长任务必须使用 `--resume`。
- 单条失败不会中断全量；连续失败达到阈值会自动暂停。
- `临时问题反馈/`、`logs/`、CSV/XLSX、媒体文件不纳入 Git。
