#!/usr/bin/env python3
"""
混合探测脚本：ASR + 文字钉 OCR/VLM 双链路

对每条视频：
  1. 下载视频 -> 抽音频 -> ASR
  2. 如果 ASR 文本有效 -> 口播视频
  3. 如果 ASR 无效 -> 抽关键帧 -> VLM 识别文字钉 -> 文字钉视频 / 疑似无文案

用法:
  # 按账号批量
  python3 probe_text_pin.py \
      --sec-uid "MS4wLjABAAAA..." --max-count 10

  # 指定视频 ID（逗号分隔）
  python3 probe_text_pin.py \
      --aweme-ids "7641812697029964002,7641811371705016483,7641646831311021538"

  # 断点续跑
  python3 probe_text_pin.py \
      --sec-uid "MS4wLjABAAAA..." --max-count 100 --resume

依赖:
  - f2>=0.0.1.6
  - ffmpeg
  - httpx（f2 已依赖）
"""

import argparse
import asyncio
import base64
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher
from typing import Optional

# 清除 httpx 不支持的 socks5h 代理变量（保留 HTTP_PROXY/HTTPS_PROXY）
for _key in ("ALL_PROXY", "all_proxy", "FTP_PROXY", "ftp_proxy", "GRPC_PROXY", "grpc_proxy", "RSYNC_PROXY"):
    os.environ.pop(_key, None)

LOCAL_DEPS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "临时问题反馈", "python_deps")
if os.path.isdir(LOCAL_DEPS) and LOCAL_DEPS not in sys.path:
    sys.path.insert(0, LOCAL_DEPS)

# Sandbox workaround: /**/*secret* glob blocks stdlib secrets.py.
# f2 only needs token_bytes which is equivalent to os.urandom.
if "secrets" not in sys.modules:
    class _SecretsShim:
        token_bytes = staticmethod(os.urandom)
    sys.modules["secrets"] = _SecretsShim

TZ = timezone(timedelta(hours=8))
__version__ = "0.2.0"
CHINESE_PATTERN = re.compile(r"[一-鿿㆐-㆟]")

# ── ASR 有效性判断 ──
NOISE_TOKENS = re.compile(r"[嗯啊哎诶哦噢唔うんあ🎼♪♫✨]")
MIN_CHINESE_CHARS = 30
SUCCESS_VIDEO_TYPES = {"口播视频", "文字钉视频", "疑似无文案"}
OUTPUT_FIELDS = [
    "aweme_id", "desc", "create_time", "duration_sec",
    "digg_count",
    "video_type", "script_text", "script_source",
    "asr_text", "text_pin_text",
    "asr_status", "ocr_status", "error",
]


def count_chinese(text: str) -> int:
    return len(CHINESE_PATTERN.findall(text))


def noise_ratio(text: str) -> float:
    """语气词/音乐符号占比"""
    if not text:
        return 1.0
    noise = len(NOISE_TOKENS.findall(text))
    return noise / max(len(text), 1)


def normalize_text(text: str) -> str:
    """压缩空白，便于判断短噪声和重复内容。"""
    return re.sub(r"\s+", "", text or "")


def is_valid_asr_text(text: str) -> bool:
    """判断 ASR 结果是否为有效口播文案"""
    if not text or not text.strip():
        return False
    text = text.strip()
    normalized = normalize_text(text)
    chinese_count = count_chinese(normalized)
    if chinese_count < MIN_CHINESE_CHARS:
        return False
    if noise_ratio(normalized) > 0.5:
        return False
    chinese_chars = CHINESE_PATTERN.findall(normalized)
    if chinese_chars and len(set(chinese_chars)) <= 6 and chinese_count >= 10:
        return False
    short_noise_phrases = ("好吃", "嗯", "啊", "哇", "香", "太香了")
    reduced = normalized
    for phrase in short_noise_phrases:
        reduced = reduced.replace(phrase, "")
    if count_chinese(reduced) < 12:
        return False
    return True


def make_empty_result(post: dict) -> dict:
    return {
        "aweme_id": post.get("aweme_id", ""),
        "desc": post.get("desc", ""),
        "create_time": post.get("create_time", ""),
        "duration_sec": post.get("duration_sec", 0),
        "digg_count": post.get("digg_count", 0),
        "video_type": "需人工复核",
        "script_text": "",
        "script_source": "none",
        "asr_text": "",
        "text_pin_text": "",
        "asr_status": "skipped",
        "ocr_status": "skipped",
        "error": "",
    }


def add_error(result: dict, message: str):
    if not message:
        return
    if result.get("error"):
        result["error"] = f"{result['error']}；{message}"
    else:
        result["error"] = message


def is_successful_result(row: dict) -> bool:
    video_type = (row.get("video_type") or "").strip()
    script_source = (row.get("script_source") or "").strip()
    if video_type in {"口播视频", "文字钉视频"}:
        return bool((row.get("script_text") or "").strip())
    if video_type in SUCCESS_VIDEO_TYPES and video_type == "疑似无文案":
        return script_source == "none" and (row.get("ocr_status") or "").strip() in {"no_text_pin", "success"}
    return False


def cleanup_files(paths: list[str]):
    for path in paths:
        if not path:
            continue
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass


def ts_to_str(ts: int) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=TZ).strftime("%Y-%m-%d %H:%M:%S")


def resolve_ffmpeg() -> Optional[str]:
    candidates = [
        os.environ.get("FFMPEG_BINARY", ""),
        shutil.which("ffmpeg") or "",
    ]
    try:
        import imageio_ffmpeg
        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    candidates.extend([
        "/Applications/剪映专业版.app/Contents/Resources/ffmpeg",
        "/Applications/iShot.app/Contents/Resources/ARM/ffmpeg",
        "/Applications/iShot.app/Contents/Resources/Intel/ffmpeg",
    ])
    for path in candidates:
        if path and os.path.exists(path) and os.access(path, os.X_OK):
            try:
                probe = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=5)
                if probe.returncode == 0:
                    return path
            except Exception:
                continue
    return None


# ═══════════════════════════════════════════════════
# ASR
# ═══════════════════════════════════════════════════


def asr_siliconflow(audio_path: str, api_key: str) -> str:
    import httpx

    url = "https://api.siliconflow.cn/v1/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"}

    with open(audio_path, "rb") as f:
        files = {"file": (os.path.basename(audio_path), f, "audio/wav")}
        data = {"model": "FunAudioLLM/SenseVoiceSmall"}
        resp = httpx.post(url, headers=headers, files=files, data=data, timeout=120)

    if resp.status_code != 200:
        raise RuntimeError(f"SiliconFlow ASR error {resp.status_code}: {resp.text[:300]}")

    return resp.json().get("text", "").strip()


# ═══════════════════════════════════════════════════
# OCR / VLM (文字钉识别)
# ═══════════════════════════════════════════════════

OCR_PROMPT = """请识别这个短视频截图里的"文字钉文案"。

文字钉文案定义：
- 通常位于画面上方或中上部；
- 白色粗体，黑色描边；
- 多行固定展示；
- 是视频作者加在画面上的主要文案。

不要识别：
- 商品包装上的文字；
- 品牌 logo；
- 视频播放器控件；
- 背景里的电脑/桌面文字；
- 评论、话题、标题。

请只返回 JSON：
{
  "has_text_pin": true/false,
  "text": "识别出的文字，按原换行"
}"""


def ocr_siliconflow(image_path: str, api_key: str) -> dict:
    """调用硅基流动 Qwen3-VL 识别文字钉"""
    import httpx

    with open(image_path, "rb") as f:
        img_b64 = base64.b64encode(f.read()).decode("utf-8")

    mime = "image/png"
    if image_path.lower().endswith(".jpg") or image_path.lower().endswith(".jpeg"):
        mime = "image/jpeg"

    body = {
        "model": "Qwen/Qwen3-VL-8B-Instruct",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{img_b64}"}},
                    {"type": "text", "text": OCR_PROMPT},
                ],
            }
        ],
        "temperature": 0.1,
        "max_tokens": 1024,
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    resp = httpx.post(
        "https://api.siliconflow.cn/v1/chat/completions",
        headers=headers,
        json=body,
        timeout=120,
    )

    if resp.status_code != 200:
        raise RuntimeError(f"SiliconFlow OCR error {resp.status_code}: {resp.text[:300]}")

    content = resp.json()["choices"][0]["message"]["content"]

    try:
        json_str = content
        if "```json" in json_str:
            json_str = json_str.split("```json")[1].split("```")[0]
        elif "```" in json_str:
            json_str = json_str.split("```")[1].split("```")[0]
        parsed = json.loads(json_str.strip())
        if not isinstance(parsed, dict):
            return {"has_text_pin": False, "text": ""}
        return {
            "has_text_pin": bool(parsed.get("has_text_pin")),
            "text": str(parsed.get("text") or "").strip(),
        }
    except json.JSONDecodeError:
        return {"has_text_pin": False, "text": ""}


# ═══════════════════════════════════════════════════
# Video download & audio extraction
# ═══════════════════════════════════════════════════


def pick_url_from_addr(addr: object) -> Optional[str]:
    if not isinstance(addr, dict):
        return None
    for key in ("url_list", "url_list_265"):
        urls = addr.get(key)
        if isinstance(urls, list):
            for url in urls:
                if isinstance(url, str) and url.startswith(("http://", "https://")):
                    return url
    for key in ("url", "src"):
        url = addr.get(key)
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            return url
    return None


def iter_video_addr_dicts(value: object):
    if isinstance(value, dict):
        for key in (
            "play_addr", "download_addr", "play_api", "download_api",
            "play_addr_265", "play_addr_h264", "play_addr_bytevc1",
        ):
            if key in value:
                yield value[key]
        for child in value.values():
            yield from iter_video_addr_dicts(child)
    elif isinstance(value, list):
        for item in value:
            yield from iter_video_addr_dicts(item)


def get_video_url(raw: dict, debug: bool = False) -> Optional[str]:
    """从详情结构里尽量宽松地提取可下载播放地址。"""
    try:
        details = [raw.get("aweme_detail", {}), raw]
        for detail_idx, detail in enumerate(details):
            video = detail.get("video", {}) if isinstance(detail, dict) else {}
            for addr in iter_video_addr_dicts(video):
                url = pick_url_from_addr(addr)
                if url:
                    return url
            # 如果外层 detail 有 video 但走完了还没找到，采集结构信息
            if debug and isinstance(detail, dict) and detail.get("video"):
                v = detail["video"]
                if isinstance(v, dict):
                    # 安全输出：只打印第一层 key 和 play_addr/download_addr 等关键 key
                    video_keys = list(v.keys())
                    play_addr = v.get("play_addr")
                    download_addr = v.get("download_addr")
                    print(f"  [DEBUG get_video_url] detail[{detail_idx}] video keys: {video_keys}")
                    print(f"  [DEBUG get_video_url] play_addr type={type(play_addr).__name__}, download_addr type={type(download_addr).__name__}")
                    if isinstance(play_addr, dict):
                        print(f"  [DEBUG get_video_url] play_addr keys: {list(play_addr.keys())}")
                        for k, val in play_addr.items():
                            if isinstance(val, list):
                                print(f"  [DEBUG get_video_url]   play_addr['{k}'] list len={len(val)}")
                            elif isinstance(val, str):
                                print(f"  [DEBUG get_video_url]   play_addr['{k}'] str len={len(val)}")
                    if isinstance(download_addr, dict):
                        print(f"  [DEBUG get_video_url] download_addr keys: {list(download_addr.keys())}")
                elif isinstance(v, (list, str)):
                    print(f"  [DEBUG get_video_url] video is {type(v).__name__}, len={len(v) if hasattr(v, '__len__') else '?'}")
        # 如果两轮都没找到，看 raw 顶层有没有 video 之外的候选
        if debug:
            top_keys = [k for k in raw.keys() if k != "aweme_detail"]
            print(f"  [DEBUG get_video_url] raw top-level keys (excluding aweme_detail): {top_keys}")
    except Exception as e:
        if debug:
            print(f"  [DEBUG get_video_url] exception: {e}")
    return None


def download_video(url: str, output_path: str, cookie: str, retries: int = 2) -> bool:
    import urllib.request

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.douyin.com/",
        "Cookie": cookie,
    }

    last_error = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                with open(output_path, "wb") as f:
                    f.write(resp.read())
            return True
        except Exception as e:
            last_error = e
            if attempt < retries:
                time.sleep(2)

    raise RuntimeError(f"下载失败（{retries + 1}次尝试）: {last_error}")


def extract_audio(video_path: str, audio_path: str) -> bool:
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("未检测到 ffmpeg")

    cmd = [ffmpeg, "-y", "-i", video_path, "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", audio_path]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg 抽音频失败: {result.stderr[:300]}")
    return True


def extract_frames(video_path: str, output_dir: str, aweme_id: str, timestamps: list) -> list[str]:
    """抽关键帧，返回帧文件路径列表"""
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("未检测到 ffmpeg")

    frame_paths = []
    for ts in timestamps:
        frame_path = os.path.join(output_dir, f"{aweme_id}_{ts:.1f}s.png")
        cmd = [
            ffmpeg, "-y",
            "-ss", str(ts),
            "-i", video_path,
            "-vframes", "1",
            "-q:v", "2",
            frame_path,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 0 and os.path.exists(frame_path):
            frame_paths.append(frame_path)
    return frame_paths


# ═══════════════════════════════════════════════════
# Multi-frame consistency
# ═══════════════════════════════════════════════════


def text_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def check_frame_consistency(ocr_results: list[dict]) -> tuple[bool, str, int]:
    """
    判断多帧 OCR 结果是否一致（文字钉是固定文案，多帧应相近）。

    返回: (is_consistent, best_text, consistent_frame_count)
    """
    texts = [r.get("text", "").strip() for r in ocr_results if r.get("has_text_pin") and r.get("text", "").strip()]
    if not texts:
        return (False, "", 0)

    if len(texts) == 1:
        return (True, texts[0], 1)

    consistent_count = 1
    for i in range(1, len(texts)):
        if text_similarity(texts[0], texts[i]) >= 0.6:
            consistent_count += 1

    best = max(texts, key=len)
    is_consistent = consistent_count >= 2 or (len(texts) == 1 and len(best) > 15)
    return (is_consistent, best, consistent_count)


# ═══════════════════════════════════════════════════
# Resume support
# ═══════════════════════════════════════════════════


def load_existing_results(csv_path: str) -> list[dict]:
    """读取已有 summary.csv，供断点续跑合并输出。"""
    if not os.path.exists(csv_path):
        return []
    try:
        with open(csv_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            return [{field: row.get(field, "") for field in OUTPUT_FIELDS} for row in reader]
    except Exception:
        return []


def load_processed_ids(csv_path: str) -> set[str]:
    """从已有 summary.csv 读取成功处理的 aweme_id。"""
    ids = set()
    for row in load_existing_results(csv_path):
        aid = row.get("aweme_id", "").strip()
        if aid and is_successful_result(row):
            ids.add(aid)
    return ids


# ═══════════════════════════════════════════════════
# Main probe logic
# ═══════════════════════════════════════════════════


async def fetch_posts(handler, sec_user_id: str, max_count: int,
                   min_likes: int = 0, min_date_ts: int = 0) -> list[dict]:
    """拉取视频列表，支持最低点赞数和最低日期筛选。"""
    all_posts = []
    async for page in handler.fetch_user_post_videos(
        sec_user_id=sec_user_id,
        max_cursor=0,
        page_counts=min(max_count, 20),
        max_counts=max_count,
    ):
        raw = page._to_raw()
        aweme_list = raw.get("aweme_list", [])
        if not aweme_list:
            break
        for aweme in aweme_list:
            create_ts = aweme.get("create_time", 0)
            duration = aweme.get("video", {}).get("duration", 0) if aweme.get("video") else 0
            stats = aweme.get("statistics", {}) if isinstance(aweme, dict) else {}
            digg = stats.get("digg_count", 0) or 0
            all_posts.append({
                "aweme_id": aweme.get("aweme_id", ""),
                "desc": aweme.get("desc", ""),
                "create_time": ts_to_str(create_ts),
                "create_ts": create_ts,
                "duration_sec": round(duration / 1000, 1) if duration else 0,
                "digg_count": digg,
            })
        print(f"  [列表] 已获取 {len(all_posts)} 条")
        # 如果翻到比 min_date 更早的视频，停止翻页（列表按时间倒序）
        if min_date_ts and aweme_list:
            oldest_ts = min(a.get("create_time", 0) for a in aweme_list if isinstance(a, dict))
            if oldest_ts > 0 and oldest_ts < min_date_ts:
                print(f"  [列表] 已翻到 {min_date_ts} 之前，停止翻页")
                break
    return all_posts


async def probe_one(
    handler, post: dict,
    output_dir: str, api_key: str, cookie: str,
    keep_media: bool, debug_video_url: bool = False,
) -> dict:
    """处理单条视频：ASR -> OCR fallback"""
    aweme_id = post["aweme_id"]
    result = make_empty_result(post)

    media_dir = os.path.join(output_dir, "media")
    audio_dir = os.path.join(output_dir, "audio")
    frames_dir = os.path.join(output_dir, "frames")
    for d in [media_dir, audio_dir, frames_dir]:
        os.makedirs(d, exist_ok=True)

    video_path = os.path.join(media_dir, f"{aweme_id}.mp4")
    audio_path = os.path.join(audio_dir, f"{aweme_id}.wav")
    frame_paths: list[str] = []

    try:
        # Step 1: Get detail
        try:
            video = await handler.fetch_one_video(aweme_id=aweme_id)
            raw = video._to_raw()
            detail = raw.get("aweme_detail", {})
            if detail:
                result["desc"] = detail.get("desc", "") or result["desc"]
                create_ts = detail.get("create_time", 0)
                if create_ts:
                    result["create_time"] = ts_to_str(create_ts)
                dur = detail.get("video", {}).get("duration", 0)
                if dur:
                    result["duration_sec"] = round(dur / 1000, 1)
        except Exception as e:
            add_error(result, f"详情接口失败: {e}")
            return result

        # Step 2: Download
        url = get_video_url(raw, debug=debug_video_url)
        if not url:
            add_error(result, "未找到视频播放地址")
            return result

        try:
            download_video(url, video_path, cookie)
        except Exception as e:
            add_error(result, f"视频下载失败: {e}")
            return result

        # Step 3: Extract audio + ASR
        try:
            extract_audio(video_path, audio_path)
        except Exception as e:
            add_error(result, f"音频抽取失败: {e}")
            return result

        asr_text = ""
        try:
            asr_text = asr_siliconflow(audio_path, api_key)
            result["asr_text"] = asr_text
            result["asr_status"] = "success"
        except Exception as e:
            result["asr_status"] = "failed"
            add_error(result, f"ASR 失败: {e}")

        # Step 4: Judge ASR validity
        if is_valid_asr_text(asr_text):
            result["video_type"] = "口播视频"
            result["script_text"] = asr_text
            result["script_source"] = "asr"
            return result

        if result["asr_status"] == "success":
            result["asr_status"] = "invalid"

        # Step 5: OCR fallback — extract key frames
        dur = float(result["duration_sec"] or 0)
        if dur <= 1.0:
            timestamps = [0.5]
        elif dur <= 2.0:
            timestamps = [0.5, 1.0]
        else:
            timestamps = [0.5, 1.0, 2.0]

        try:
            frame_paths = extract_frames(video_path, frames_dir, aweme_id, timestamps)
        except Exception as e:
            result["ocr_status"] = "failed"
            add_error(result, f"抽帧失败: {e}")
            return result

        if not frame_paths:
            result["ocr_status"] = "failed"
            add_error(result, "抽帧结果为空")
            return result

        # Step 6: OCR each frame
        ocr_results = []
        ocr_errors = []
        ocr_success_calls = 0
        for fp in frame_paths:
            try:
                ocr_results.append(ocr_siliconflow(fp, api_key))
                ocr_success_calls += 1
            except Exception as e:
                ocr_errors.append(str(e))
                ocr_results.append({"has_text_pin": False, "text": ""})

        if ocr_success_calls == 0:
            result["ocr_status"] = "failed"
            first_error = ocr_errors[0] if ocr_errors else "未知错误"
            add_error(result, f"OCR 失败: {first_error}")
            return result

        # Step 7: Classify based on OCR
        is_consistent, best_text, consistent_count = check_frame_consistency(ocr_results)
        text_chinese_count = count_chinese(best_text)

        if is_consistent and best_text and text_chinese_count >= 4:
            result["video_type"] = "文字钉视频"
            result["script_text"] = best_text
            result["script_source"] = "text_pin_ocr"
            result["text_pin_text"] = best_text
            result["ocr_status"] = f"success:{consistent_count}/{len(frame_paths)}"
        else:
            result["video_type"] = "疑似无文案"
            result["script_source"] = "none"
            result["text_pin_text"] = best_text
            result["ocr_status"] = "no_text_pin"

        return result
    finally:
        if not keep_media:
            cleanup_files([video_path, audio_path, *frame_paths])



def append_result_to_csv(result: dict, csv_path: str):
    """增量追加单条结果到 CSV。文件不存在时自动创建并写表头。"""
    os.makedirs(os.path.dirname(csv_path), exist_ok=True)
    write_header = not os.path.exists(csv_path)
    with open(csv_path, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_FIELDS, extrasaction="ignore")
        if write_header:
            writer.writeheader()
        writer.writerow({field: result.get(field, "") for field in OUTPUT_FIELDS})


def write_summary(results: list[dict], output_dir: str):
    # CSV
    csv_path = os.path.join(output_dir, "summary.csv")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        clean = [{field: r.get(field, "") for field in OUTPUT_FIELDS} for r in results]
        writer.writerows(clean)

    # MD
    md_path = os.path.join(output_dir, "summary.md")
    total = len(results)
    koubo = sum(1 for r in results if r.get("video_type") == "口播视频")
    wenzi = sum(1 for r in results if r.get("video_type") == "文字钉视频")
    none_type = sum(1 for r in results if r.get("video_type") == "疑似无文案")
    manual = sum(1 for r in results if r.get("video_type") == "需人工复核")
    valid_total = koubo + wenzi

    lines = [
        "# ASR + 文字钉 OCR 探测报告",
        "",
        f"**探测时间**: {datetime.now(tz=TZ).strftime('%Y-%m-%d %H:%M:%S')}",
        f"**探测条数**: {total}",
        "",
        "## 结果统计",
        "",
        f"| 类型 | 数量 | 占比 |",
        f"|------|------|------|",
    ]
    if total > 0:
        lines.append(f"| 口播视频 | {koubo} | {koubo/total*100:.0f}% |")
        lines.append(f"| 文字钉视频 | {wenzi} | {wenzi/total*100:.0f}% |")
        lines.append(f"| 疑似无文案 | {none_type} | {none_type/total*100:.0f}% |")
        lines.append(f"| 需人工复核 | {manual} | {manual/total*100:.0f}% |")
    lines.extend([
        "",
        "## 有效覆盖率",
        "",
    ])
    if total > 0:
        lines.append(f"{valid_total}/{total} 条获得可用文案，覆盖率 {valid_total/total*100:.0f}%。")

    # 样例预览
    lines.extend([
        "",
        "## 样例预览",
        "",
    ])
    for label, key in [("口播视频", "口播视频"), ("文字钉视频", "文字钉视频")]:
        samples = [r for r in results if r.get("video_type") == key]
        if samples:
            r = samples[0]
            lines.append(f"### {label}: {r.get('aweme_id', '')}")
            lines.append(f"- 时长: {r.get('duration_sec', '')}s")
            lines.append(f"- 原标题: {str(r.get('desc', ''))[:80]}")
            lines.append(f"- 来源: {r.get('script_source', '')}")
            lines.append(f"- 提取文案:")
            lines.append(f"")
            script_preview = str(r.get('script_text', ''))[:300]
            lines.append(f"  > {script_preview.replace(chr(10), chr(10) + '  > ')}")
            lines.append(f"")

    # 逐条详情
    lines.extend([
        "## 逐条详情",
        "",
    ])
    for r in results:
        lines.append(f"- **{r.get('aweme_id', '')}** | {r.get('video_type', '')} | "
                     f"source={r.get('script_source', '')} | asr={r.get('asr_status', '')} | "
                     f"ocr={r.get('ocr_status', '')}")
        if r.get("error"):
            lines.append(f"  - 错误: {str(r.get('error', ''))[:120]}")

    lines.extend([
        "",
        "## 风险与待办",
        "",
        "- 文字钉 OCR 依赖 VLM 模型，需要网络和 API 额度",
        "- 疑似无文案 / 需人工复核 类型建议人工复查",
        "- 抽帧时间戳 0.5s/1.0s/2.0s 默认适配大部分视频",
    ])

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    return csv_path, md_path


async def main():
    parser = argparse.ArgumentParser(description="抖音视频 ASR + 文字钉 OCR 混合探测")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--sec-uid", default=None, help="目标账号 sec_uid")
    parser.add_argument("--aweme-ids", default=None, help="指定视频 ID，逗号分隔（忽略 --sec-uid 和 --max-count）")
    parser.add_argument("--max-count", type=int, default=3, help="最多探测条数（默认 3）")
    parser.add_argument("--output-dir", default=None, help="输出目录（默认: 临时问题反馈/probe_text_pin/）")
    parser.add_argument("--keep-media", action="store_true", help="保留临时文件")
    parser.add_argument("--resume", action="store_true", help="断点续跑：跳过已有 summary.csv 中成功处理的视频")
    parser.add_argument("--max-consecutive-failures", type=int, default=5,
                        help="连续失败阈值，达到后自动暂停（默认 5）")
    parser.add_argument("--detail-sleep", type=float, default=2.0, help="处理间隔秒数（默认 2）")
    parser.add_argument("--min-likes", type=int, default=0, help="最低点赞数筛选（默认 0=不筛选）")
    parser.add_argument("--min-date", default=None, help="最早发布日期 YYYY-MM-DD（默认不限制）")
    parser.add_argument("--list-only", action="store_true", help="仅拉取列表并筛选，不下载/提取文案")
    parser.add_argument("--debug-video-url", action="store_true", help="调试播放地址结构，仅排查下载地址失败时使用")
    args = parser.parse_args()

    # Cookie
    cookie = os.environ.get("DOUYIN_COOKIE", "")
    if not cookie:
        print("❌ 未检测到 DOUYIN_COOKIE 环境变量。")
        sys.exit(1)

    # API key / ffmpeg are only needed when extracting scripts.
    api_key = ""
    ffmpeg_path = ""
    if not args.list_only:
        api_key = os.environ.get("SILICONFLOW_API_KEY", "")
        if not api_key:
            print("❌ 未设置 SILICONFLOW_API_KEY 环境变量。")
            sys.exit(1)

        ffmpeg_path = resolve_ffmpeg()
        if not ffmpeg_path:
            print("❌ 未检测到 ffmpeg。请先安装: brew install ffmpeg")
            sys.exit(1)

    # 验证参数
    if not args.sec_uid and not args.aweme_ids:
        print("❌ 必须提供 --sec-uid 或 --aweme-ids")
        sys.exit(1)
    if args.max_count <= 0 and not args.aweme_ids:
        print("❌ --max-count 必须大于 0")
        sys.exit(1)

    # Output dir
    output_dir = args.output_dir or os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "临时问题反馈", "probe_text_pin"
    )
    os.makedirs(output_dir, exist_ok=True)

    # Resume: load already-processed IDs
    existing_results = []
    processed_ids = set()
    csv_path = os.path.join(output_dir, "summary.csv")
    if args.resume:
        existing_results = load_existing_results(csv_path)
        processed_ids = {r["aweme_id"] for r in existing_results if is_successful_result(r)}
        print(f"📋 断点续跑: 已成功处理 {len(processed_ids)} 条，将跳过")

    # Parse min date
    min_date_ts = 0
    if args.min_date:
        try:
            from datetime import datetime as dt_parse
            min_date_ts = int(dt_parse.strptime(args.min_date, "%Y-%m-%d").replace(tzinfo=TZ).timestamp())
        except ValueError:
            print(f"❌ --min-date 格式错误: {args.min_date}，应为 YYYY-MM-DD")
            sys.exit(1)

    print("=" * 70)
    print("抖音视频 ASR + 文字钉 OCR 混合探测")
    print("=" * 70)
    if args.aweme_ids:
        print(f"指定视频: {args.aweme_ids}")
    else:
        print(f"目标账号: {args.sec_uid}")
        print(f"最多探测: {args.max_count} 条")
    if args.min_likes:
        print(f"最低点赞: {args.min_likes}")
    if args.min_date:
        print(f"最早日期: {args.min_date}")
    if args.list_only:
        print("模式: 仅列表（不提取文案）")
    print(f"ASR/OCR: SiliconFlow (SenseVoiceSmall + Qwen3-VL)")
    if not args.list_only:
        print(f"ffmpeg: {ffmpeg_path}")
    print(f"输出目录: {output_dir}")
    print("Cookie: 已从 DOUYIN_COOKIE 读取")
    if not args.list_only:
        print("API Key: 已从 SILICONFLOW_API_KEY 读取")
    print(f"保留媒体: {'是' if args.keep_media else '否'}")
    print()

    from f2.apps.douyin.handler import DouyinHandler

    # Handler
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
        "timeout": 10,
    }
    handler = DouyinHandler(kwargs)

    # Build post list
    if args.aweme_ids:
        # Direct mode: process specific aweme IDs
        ids = [x.strip() for x in args.aweme_ids.split(",") if x.strip()]
        posts = [{"aweme_id": aid, "desc": "", "create_time": "", "create_ts": 0, "duration_sec": 0, "digg_count": 0} for aid in ids]
        print(f"── 直接模式: {len(posts)} 个指定视频 ──\n")
    else:
        # List mode: fetch from account
        print("── 第一步: 拉取视频列表 ──")
        posts = await fetch_posts(handler, args.sec_uid, args.max_count,
                                  min_likes=args.min_likes, min_date_ts=min_date_ts)
        print(f"获取到 {len(posts)} 条视频\n")
        if not posts:
            print("❌ 没有获取到视频")
            sys.exit(1)

    # Filter out already-processed
    if processed_ids:
        original_count = len(posts)
        posts = [p for p in posts if p["aweme_id"] not in processed_ids]
        skipped = original_count - len(posts)
        if skipped > 0:
            print(f"⏭️ 跳过已处理 {skipped} 条，剩余 {len(posts)} 条\n")

    # Filter by min_likes (对 --aweme-ids 模式可能无点赞数据，跳过筛选)
    if args.min_likes and not args.aweme_ids:
        before = len(posts)
        posts = [p for p in posts if p.get("digg_count", 0) >= args.min_likes]
        filtered = before - len(posts)
        if filtered > 0:
            print(f"🔍 点赞 < {args.min_likes}: 过滤 {filtered} 条，剩余 {len(posts)} 条\n")

    # Filter by min_date (对 --aweme-ids 模式跳过)
    if min_date_ts and not args.aweme_ids:
        before = len(posts)
        posts = [p for p in posts if p.get("create_ts", 0) >= min_date_ts]
        filtered = before - len(posts)
        if filtered > 0:
            print(f"📅 发布日期 < {args.min_date}: 过滤 {filtered} 条，剩余 {len(posts)} 条\n")

    if not posts:
        print("✅ 没有符合条件的视频需要处理。")
        sys.exit(0)

    # --list-only: 仅输出候选列表
    if args.list_only:
        candidates_path = os.path.join(output_dir, "candidates.csv")
        with open(candidates_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["aweme_id", "desc", "create_time", "digg_count", "duration_sec"])
            writer.writeheader()
            for p in posts:
                writer.writerow({
                    "aweme_id": p["aweme_id"],
                    "desc": p["desc"],
                    "create_time": p["create_time"],
                    "digg_count": p["digg_count"],
                    "duration_sec": p["duration_sec"],
                })
        # Summary
        like_counts = [p.get("digg_count", 0) for p in posts]
        print(f"\n── 候选列表汇总 ──")
        print(f"符合条件的视频: {len(posts)} 条")
        if like_counts:
            print(f"点赞范围: {min(like_counts)} ~ {max(like_counts)}")
        print(f"候选列表已保存: {candidates_path}")
        print(f"\n下一步: 去掉 --list-only 并加上 --resume 开始提取文案")
        sys.exit(0)

    # Process
    print("── 处理（ASR → 文字钉 OCR fallback）──")
    results = []
    consecutive_failures = 0

    for i, post in enumerate(posts):
        print(f"[{i+1}/{len(posts)}] {post['aweme_id']} ...", end=" ", flush=True)
        try:
            result = await probe_one(
                handler, post, output_dir, api_key, cookie,
                args.keep_media, args.debug_video_url,
            )
        except Exception as e:
            result = {
                "aweme_id": post["aweme_id"],
                "desc": post.get("desc", ""),
                "create_time": post.get("create_time", ""),
                "duration_sec": post.get("duration_sec", 0),
                "video_type": "需人工复核",
                "script_text": "",
                "script_source": "none",
                "asr_text": "",
                "text_pin_text": "",
                "asr_status": "failed",
                "ocr_status": "skipped",
                "error": f"未预期异常: {e}",
            }

        vt = result["video_type"]
        src = result["script_source"]
        text_len = len(result["script_text"])

        if vt == "需人工复核":
            icon = "❌"
            consecutive_failures += 1
        elif vt == "疑似无文案":
            icon = "⚠️"
            consecutive_failures += 1
        else:
            icon = "✅"
            consecutive_failures = 0

        print(f"{icon} [{vt}] {src} ({text_len}字)")

        results.append(result)
        # 增量写入 CSV，防止中断丢失进度
        append_result_to_csv(result, csv_path)

        # Auto-pause on consecutive failures
        if consecutive_failures >= args.max_consecutive_failures:
            print(f"\n⛔ 连续失败 {consecutive_failures} 次，达到阈值 {args.max_consecutive_failures}，自动暂停。")
            print(f"   已处理 {len(results)} 条，请检查问题后使用 --resume 继续。")
            break

        if i < len(posts) - 1:
            await asyncio.sleep(args.detail_sleep)

    # Output
    print(f"\n── 输出报告 ──")
    if args.resume and existing_results:
        result_by_id = {r.get("aweme_id", ""): r for r in existing_results if r.get("aweme_id")}
        for r in results:
            result_by_id[r.get("aweme_id", "")] = r
        output_results = list(result_by_id.values())
    else:
        output_results = results

    csv_path, md_path = write_summary(output_results, output_dir)
    print(f"CSV: {csv_path}")
    print(f"报告: {md_path}")

    stats = {}
    for r in results:
        vt = r["video_type"]
        stats[vt] = stats.get(vt, 0) + 1

    print(f"\n{'=' * 70}")
    print(f"探测完成: 总计 {len(results)}")
    for k, v in sorted(stats.items()):
        print(f"  {k}: {v}")
    print(f"{'=' * 70}")


if __name__ == "__main__":
    asyncio.run(main())
