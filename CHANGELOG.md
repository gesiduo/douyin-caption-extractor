# Changelog

## 0.2.0 - 2026-05-21

- 新增 `probe_text_pin.py`，支持抖音视频真实文案提取：
  - 口播视频：下载视频、抽音频、调用 ASR 输出完整口播文案。
  - 文字钉视频：ASR 无效后抽关键帧，调用视觉模型识别画面固定大字文案。
- 新增 `--aweme-ids`、`--resume`、`--keep-media`、`--output-dir`、`--min-likes`、`--min-date`、`--list-only` 等参数。
- 增加增量 CSV 写入，长任务中断后可用 `--resume` 继续。
- 输出字段新增 `video_type`、`script_text`、`script_source`、`asr_text`、`text_pin_text`、`asr_status`、`ocr_status`、`error`。
- 凭证只从环境变量读取：`DOUYIN_COOKIE`、`SILICONFLOW_API_KEY`。
- 默认不提交运行日志、临时报告、CSV/XLSX 和媒体文件。

## 0.1.0 - 2026-05-20

- 初始版本：基于抖音标题/描述导出视频元数据和标题文案。
