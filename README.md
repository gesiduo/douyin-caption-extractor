# 抖音短视频文案提取

批量导出任意抖音账号的历史视频文案（标题/描述），自动过滤非口播脚本类内容，输出为 CSV。

## 适用场景

- 研究竞品账号的内容策略
- 批量收集口播脚本素材
- 分析高赞文案的共性规律
- 内容创作者的灵感库建设

## 工作原理

1. **数据获取**：基于 [f2](https://github.com/Johnserf-Seed/f2) 库调用抖音 Web API，自动处理 X-Bogus 签名和分页
2. **智能过滤**：通过"字数 + 产品细节关键词"双指标，识别并标记非脚本内容（礼物晒单、互动诱导、纯情绪帖等）
3. **CSV 导出**：UTF-8 BOM 编码，Excel / Numbers 直接打开不乱码

## 快速开始

### 环境要求

- Python 3.9+
- Chrome 浏览器（用于获取 Cookie）

### 安装

```bash
git clone https://github.com/你的用户名/douyin-caption-extractor.git
cd douyin-caption-extractor
pip install -r requirements.txt
```

### 使用步骤

**1. 获取目标账号的 sec_uid**

在浏览器打开目标抖音主页，URL 中 `/user/` 后面的字符串：

```
https://www.douyin.com/user/MS4wLjABAAAAxxxxx...
                              ← 复制这一段 ──→
```

**2. 获取你的抖音 Cookie**

- Chrome 打开 [douyin.com](https://www.douyin.com) 并扫码登录
- 按 `Cmd+Option+I` (Mac) 或 `F12` (Windows) 打开开发者工具
- 切换到 **Application** 标签 → Cookies → `www.douyin.com`
- 把所有 Name 和 Value 拼接为 `name1=value1; name2=value2; ...` 格式

**3. 运行**

```bash
python3 douyin_caption_extractor.py \
    --sec-uid "MS4wLjABAAAA..." \
    --cookie "ttwid=...; sessionid=...; ..." \
    --max-count 600
```

### 参数说明

| 参数 | 必填 | 默认值 | 说明 |
|------|------|--------|------|
| `--sec-uid` | 是 | - | 目标账号的唯一标识 |
| `--cookie` | 是 | - | 你自己抖音号的 Cookie |
| `--max-count` | 否 | 600 | 最多拉取条数，0=不限制 |
| `--page-size` | 否 | 20 | 每页条数，最大 20 |
| `--sleep` | 否 | 8 | 页间延迟秒数，防限流 |
| `--output` | 否 | douyin_posts.csv | 输出文件路径 |

### 输出字段

| 字段 | 说明 |
|------|------|
| `aweme_id` | 视频唯一 ID |
| `desc` | 视频文案/标题 |
| `create_time` | 发布时间（北京时间） |
| `create_ts` | Unix 时间戳 |
| `digg_count` | 点赞数 |
| `duration_ms` | 视频时长（毫秒） |
| `duration_sec` | 视频时长（秒） |
| `flag` | 空=正常脚本，`疑似非脚本`=建议剔除 |

### 过滤规则

脚本会自动标记疑似非脚本内容，规则为：

- **字数 < 75** 且 **不含产品细节关键词**

产品细节关键词包括：`配料表`、`纯可可`、`非油炸`、`你看才啥价`、`生牛乳`、`现做现发` 等 29 个。

被标记的内容通常是：礼物晒单、互动诱导、纯情绪帖、重复搬运等，不包含口播脚本。

## 注意事项

- Cookie 有效期通常为几小时到一天，过期需重新获取
- 建议页间延迟不少于 8 秒，避免触发限流
- 600 条约需 4 分钟，1200 条约需 8 分钟
- 本工具仅导出文案元数据，不下载视频文件

## License

MIT
