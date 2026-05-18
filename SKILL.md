---
name: douyin-caption-extractor
description: 抖音短视频文案批量提取（限标题）。从任意抖音账号拉取历史视频标题/描述，自动过滤非脚本内容，输出CSV。
---

# 抖音短视频文案提取

## 触发条件

当用户需要：
- 批量导出某个抖音账号的视频文案/标题
- 抓取抖音博主的所有视频描述
- 收集抖音口播脚本素材
- 分析高赞视频的文案规律

## 前置条件

1. 用户需要有自己的抖音账号（用于获取 Cookie）
2. 知道目标账号的主页链接（含 sec_uid）

## 工作流程

### 第一步：获取 sec_uid

让用户提供目标抖音账号的主页链接，URL 中 `/user/` 后面的字符串就是 sec_uid：
```
https://www.douyin.com/user/MS4wLjABAAAAxxxxx...
                          ← sec_uid ──→
```

### 第二步：获取 Cookie

指导用户：
1. Chrome 打开 douyin.com 并扫码登录
2. `Cmd+Option+I` (Mac) / `F12` (Win) 打开开发者工具
3. 切换到 **Application** 标签 → Cookies → `www.douyin.com`
4. 把所有 Name 和 Value 按 `name=value; name=value; ...` 格式拼成字符串

### 第三步：运行脚本

```bash
pip install f2>=0.0.1.6

python3 douyin_caption_extractor.py \
    --sec-uid "MS4wLjABAAAA..." \
    --cookie "ttwid=...; sessionid=..." \
    --max-count 600 \
    --output douyin_posts.csv
```

### 第四步：解读输出

CSV 包含以下字段：

| 字段 | 说明 |
|------|------|
| aweme_id | 视频唯一 ID |
| desc | 视频文案/标题 |
| create_time | 发布时间（北京时间） |
| create_ts | Unix 时间戳 |
| digg_count | 点赞数 |
| duration_ms | 视频时长（毫秒） |
| duration_sec | 视频时长（秒） |
| flag | 空=正常脚本，`疑似非脚本`=建议人工复核后剔除 |

### 第五步：筛选

在 Excel 中按 `flag` 列筛选，对标记为"疑似非脚本"的行进行人工复查，确认后批量删除。

## 过滤规则说明

脚本使用"字数 + 产品细节关键词"双指标自动标记：

- **字数 < 75** 且 **不含产品细节关键词** → 标记为疑似非脚本

被标记的通常是：
- 礼物晒单（"男朋友送的""我也收到了"）
- 互动诱导（"艾特出来""你觉得呢"）
- 纯情绪帖（无产品描述，仅感叹+标签）
- 重复搬运（相同文案多次发布）

产品细节关键词（29个）：`你看才啥价`、`配料表`、`纯可可`、`非油炸`、`原切`、`生牛乳`、`现做现发`、`不加一滴水` 等。

## 注意事项

- Cookie 有效期几小时到一天，过期需重新获取
- 页间延迟默认 8 秒，过快会触发限流
- 600 条约需 4 分钟，1200 条约需 8 分钟
- 仅导出文案元数据，不下载视频文件
