#!/usr/bin/env python3
"""
抖音短视频文案批量提取（限标题/描述文本）

依赖: pip install f2>=0.0.1.6

用法:
  python3 douyin_caption_extractor.py \
      --sec-uid "MS4wLjABAAAA..." \
      --cookie "ttwid=...; sessionid=..." \
      --max-count 600
"""

import argparse
import asyncio
import csv
import sys
from datetime import datetime, timezone, timedelta

from f2.apps.douyin.handler import DouyinHandler

# ── 产品细节关键词（正经口播脚本才有的表述） ──
SCRIPT_MARKERS = [
    "你看才啥价", "看看才啥价", "才啥价", "你看看才",
    "尝尝鲜到手", "尝鲜价", "冲销量到手",
    "配料表", "鲜鸡蛋", "纯可可", "动物奶油", "进口黄油",
    "进口", "非油炸", "原切", "不加一滴水", "现做现发",
    "生牛乳", "FD冻干", "起酥工艺", "纯牛奶和面",
    "慢熬", "不拼接", "不合成", "对半切开",
    "精选", "新品尝鲜", "薅羊毛", "新品冲销量",
]

TZ = timezone(timedelta(hours=8))


def ts_to_str(ts: int) -> str:
    """Unix 时间戳 → 北京时间字符串"""
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=TZ).strftime("%Y-%m-%d %H:%M:%S")


def has_product_detail(desc: str) -> bool:
    """判断文案是否包含产品细节描述"""
    return any(m in desc for m in SCRIPT_MARKERS)


def classify(desc: str) -> str:
    """
    分类规则:
      - 字数 < 75 且 不含产品细节关键词 → 疑似非脚本
      - 其余 → 正常脚本
    """
    if len(desc) < 75 and not has_product_detail(desc):
        return "疑似非脚本"
    return ""


async def fetch_posts(
    sec_user_id: str,
    cookie: str,
    max_count: int = 600,
    page_size: int = 20,
    sleep_sec: int = 8,
) -> list[dict]:
    """异步分页拉取用户发布的作品列表"""

    kwargs = {
        "cookie": cookie,
        "headers": {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Referer": "https://www.douyin.com/",
        },
        "proxies": {"http://": None, "https://": None},
        "timeout": sleep_sec,
    }

    handler = DouyinHandler(kwargs)
    all_posts: list[dict] = []

    try:
        async for page_filter in handler.fetch_user_post_videos(
            sec_user_id=sec_user_id,
            max_cursor=0,
            page_counts=page_size,
            max_counts=max_count,
        ):
            raw = page_filter._to_raw()
            aweme_list = raw.get("aweme_list", [])
            if not aweme_list:
                break

            for aweme in aweme_list:
                create_ts = aweme.get("create_time", 0)
                duration = (
                    aweme.get("video", {}).get("duration", 0)
                    if aweme.get("video")
                    else 0
                )
                desc = aweme.get("desc", "")

                all_posts.append(
                    {
                        "aweme_id": aweme.get("aweme_id", ""),
                        "desc": desc,
                        "create_time": ts_to_str(create_ts),
                        "create_ts": create_ts,
                        "digg_count": aweme.get("statistics", {}).get("digg_count", 0),
                        "duration_ms": duration,
                        "duration_sec": round(duration / 1000, 1) if duration else 0,
                        "flag": classify(desc),
                    }
                )

            print(
                f"  ✓ 已拉取 {len(aweme_list)} 条 (累计 {len(all_posts)})"
            )

    except Exception as e:
        print(f"\n❌ 请求失败: {e}")
        print("可能原因: Cookie 过期 / 网络问题 / 账号被限流")
        sys.exit(1)

    return all_posts


def write_csv(posts: list[dict], filename: str):
    """写入 UTF-8 BOM CSV，Excel 直接打开不乱码"""
    fieldnames = [
        "aweme_id",
        "desc",
        "create_time",
        "create_ts",
        "digg_count",
        "duration_ms",
        "duration_sec",
        "flag",
    ]
    with open(filename, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(posts)


def main():
    parser = argparse.ArgumentParser(
        description="抖音短视频文案批量提取（限标题/描述）"
    )
    parser.add_argument(
        "--sec-uid", required=True, help="目标账号的 sec_uid（从主页 URL 获取）"
    )
    parser.add_argument(
        "--cookie", required=True, help="你自己抖音号的完整 Cookie 字符串"
    )
    parser.add_argument(
        "--max-count", type=int, default=600, help="最多拉取条数，0=不限制"
    )
    parser.add_argument(
        "--page-size", type=int, default=20, help="每页条数（最大20）"
    )
    parser.add_argument(
        "--sleep", type=int, default=8, help="页间延迟秒数，防限流"
    )
    parser.add_argument(
        "--output", default="douyin_posts.csv", help="输出 CSV 文件路径"
    )
    args = parser.parse_args()

    print(f"目标账号: {args.sec_uid}")
    print(f"预计拉取: 最多 {args.max_count} 条，每页 {args.page_size} 条，间隔 {args.sleep}s")
    if args.max_count > 0:
        print(f"预计耗时: ~{args.max_count // args.page_size * args.sleep // 60} 分钟")
    print()

    posts = asyncio.run(
        fetch_posts(
            sec_user_id=args.sec_uid,
            cookie=args.cookie,
            max_count=args.max_count,
            page_size=args.page_size,
            sleep_sec=args.sleep,
        )
    )

    write_csv(posts, args.output)

    good = [p for p in posts if not p["flag"]]
    bad = [p for p in posts if p["flag"]]
    print(f"\n✅ 导出完成: {args.output}")
    print(f"   总计: {len(posts)} 条")
    print(f"   正常脚本: {len(good)} 条")
    print(f"   疑似非脚本: {len(bad)} 条")

    if posts:
        p = posts[0]
        print(f"\n── 最新一条预览 ──")
        print(f"  [{p['create_time']}] 👍{p['digg_count']} ⏱{p['duration_sec']}s")
        print(f"  {p['desc'][:120]}...")


if __name__ == "__main__":
    main()
