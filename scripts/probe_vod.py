# -*- coding: utf-8 -*-
"""点播探针：验活、测速、打分，输出 sources/vod_status.json。

流程（详见 docs/设计.md 第 5 节）：
  1. ac=list 两轮请求，第二轮延迟作为测速值，校验分类结构
  2. ac=detail / ac=videolist 拉首页，校验影片列表非空并抽样画质标记
  3. 搜索验证每 7 天一次（wd=电影，校验结构而非结果数量）
  4. 百分制打分，连续 3 次失败下线、连续 2 次成功回归
"""
import argparse
import datetime as dt
import json
import os
import random
import socket
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CANDIDATES = os.path.join(ROOT, "sources", "vod_candidates.json")
DEFAULT_STATUS = os.path.join(ROOT, "sources", "vod_status.json")

MAX_WORKERS = 8
HISTORY_KEEP = 30
SEARCH_INTERVAL_DAYS = 7
SEARCH_KEYWORD = "庆余年"
SEARCH_MISS_KEYWORD = "tvsource无此片zz9527"
FAIL_LIMIT = 3
RECOVER_LIMIT = 2
RETRY_BACKOFF = 2
RETRYABLE_ERRORS = (
    OSError,
    socket.timeout,
    socket.gaierror,
    common.SSRFError,
    TimeoutError,
)


class TransientHTTPError(RuntimeError):
    """408/429/5xx 等临时网关错误，可重试一次。"""


RETRY_ALL = RETRYABLE_ERRORS + (TransientHTTPError,)


def join_api(api: str, query: str) -> str:
    sep = "&" if "?" in api else "?"
    return api + sep + query


def ensure_ok(status: int, stage: str) -> None:
    if status == 200:
        return
    if status in (408, 429) or status >= 500:
        raise TransientHTTPError(f"{stage} HTTP {status}")
    raise RuntimeError(f"{stage} HTTP {status}")


def classify_structure(site_type: int, text: str):
    """返回 (结构是否合法, 分类数, 首页条数)。"""
    if site_type == 0 or common.looks_like_xml(text):
        categories = text.count("<type")
        items = text.count("<video>")
        return ("<class" in text or categories > 0), categories, items
    data = common.parse_lenient_json(text)
    categories = len(data.get("class") or [])
    items = len(data.get("list") or [])
    return isinstance(data.get("class"), list) and categories > 0, categories, items


def extract_items(site_type: int, text: str):
    """返回 [(vod_id, vod_name)]，搜索与首页对比共用。"""
    if site_type == 0 or common.looks_like_xml(text):
        import re

        ids = re.findall(r"<id>(.*?)</id>", text)
        names = [a or b for a, b in re.findall(
            r"<name><!\[CDATA\[(.*?)\]\]></name>|<name>(.*?)</name>", text
        )]
        return list(zip(ids, names))
    data = common.parse_lenient_json(text)
    return [
        (str(item.get("vod_id", "")), item.get("vod_name", ""))
        for item in (data.get("list") or [])
    ]


def extract_titles(site_type: int, text: str):
    return [name for _, name in extract_items(site_type, text)]


def id_overlap(a, b) -> float:
    left = {vod_id for vod_id, _ in a if vod_id}
    right = {vod_id for vod_id, _ in b if vod_id}
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def judge_search(real_items, miss_items, home_items):
    """判定搜索能力：ok / empty / ignored / irrelevant。

    - ok：真实关键词结果中至少一条标题命中
    - empty：真实关键词返回空列表
    - ignored：关键词被忽略，结果与首页或不存在词结果高度重合
    - irrelevant：有结果但标题完全不相关
    """
    hits = sum(1 for _, name in real_items if SEARCH_KEYWORD in str(name))
    if hits > 0:
        return "ok", hits
    if not real_items:
        return "empty", 0
    if id_overlap(real_items, home_items) >= 0.8:
        return "ignored", 0
    if miss_items and id_overlap(real_items, miss_items) >= 0.8:
        return "ignored", 0
    if miss_items and id_overlap(miss_items, home_items) >= 0.8:
        return "ignored", 0
    return "irrelevant", 0


def search_structure_ok(site_type: int, text: str) -> bool:
    """搜索响应只含 list 不含 class，需与分类接口分开校验。"""
    if site_type == 0 or common.looks_like_xml(text):
        return "<video" in text
    data = common.parse_lenient_json(text)
    return isinstance(data.get("list"), list)


def quality_ratio(titles) -> float:
    markers = ("4K", "2160", "蓝光", "1080", "HD")
    flat = [a or b for a, b in titles] if titles and isinstance(titles[0], tuple) else list(titles)
    if not flat:
        return 0.0
    hits = sum(1 for name in flat if any(mark in str(name).upper() for mark in markers))
    return round(hits / len(flat), 3)


def score_site(latency_ms, success_rate, categories, items, ratio_4k, search_ok):
    latency_score = max(0.0, min(40.0, 40.0 * (5000 - latency_ms) / 4700.0))
    stability_score = 25.0 * success_rate
    content_score = 20.0 * (min(categories / 15.0, 1.0) + min(items / 20.0, 1.0)) / 2.0
    quality_score = 10.0 * min(ratio_4k / 0.3, 1.0)
    search_score = 5.0 if search_ok else 0.0
    return round(latency_score + stability_score + content_score + quality_score + search_score, 1)


def search_due(previous: dict, force: bool = False) -> bool:
    if force:
        return True
    last = previous.get("last_search_at")
    if not last:
        return True
    try:
        last_day = dt.datetime.fromisoformat(last).date()
    except ValueError:
        return True
    return (dt.date.today() - last_day).days >= SEARCH_INTERVAL_DAYS


def probe_one(candidate: dict, previous: dict, force_search: bool = False) -> dict:
    site_type = candidate["type"]
    api = candidate["api"]
    result = {
        "key": candidate["key"],
        "name": candidate["name"],
        "type": site_type,
        "api": api,
        "at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "alive": False,
        "latency_ms": None,
        "categories": 0,
        "sample_count": 0,
        "ratio_4k": 0.0,
        "search_ok": previous.get("search_ok", False),
        "search_verdict": previous.get("search_verdict"),
        "search_hits": previous.get("search_hits", 0),
        "search_miss_count": previous.get("search_miss_count", 0),
        "last_search_at": previous.get("last_search_at"),
        "error": "",
    }
    def attempt():
        time.sleep(random.uniform(0.2, 0.5))
        latencies = []
        list_text = ""
        for _ in range(2):
            status, body, elapsed = common.http_get(join_api(api, "ac=list"))
            ensure_ok(status, "ac=list")
            latencies.append(elapsed)
            list_text = body.decode("utf-8", "replace")
        list_ok, categories, _ = classify_structure(site_type, list_text)
        if not list_ok:
            raise RuntimeError("分类结构非法或为空")

        detail_ac = "videolist" if site_type == 0 else "detail"
        status, body, _ = common.http_get(join_api(api, f"ac={detail_ac}&pg=1"))
        ensure_ok(status, f"ac={detail_ac}")
        detail_text = body.decode("utf-8", "replace")
        _, _, items = classify_structure(site_type, detail_text)
        if items <= 0:
            raise RuntimeError("首页影片列表为空")

        result.update(
            alive=True,
            latency_ms=latencies[-1],
            categories=categories,
            sample_count=items,
            ratio_4k=quality_ratio(extract_titles(site_type, detail_text)),
        )

        if search_due(previous, force_search):
            result["last_search_at"] = dt.date.today().isoformat()
            try:
                def search(keyword):
                    encoded = urllib.parse.quote(keyword)
                    query = f"wd={encoded}&quick=false&extend="
                    status, body, _ = common.http_get(join_api(api, query))
                    text = body.decode("utf-8", "replace")
                    if status != 200:
                        raise RuntimeError(f"search HTTP {status}")
                    return text

                real_text = search(SEARCH_KEYWORD)
                if "暂不支持搜索" in real_text or "不支持搜索" in real_text:
                    result.update(search_ok=False, search_verdict="unsupported", search_hits=0)
                else:
                    real_items = extract_items(site_type, real_text)
                    miss_text = search(SEARCH_MISS_KEYWORD)
                    miss_items = extract_items(site_type, miss_text)
                    verdict, hits = judge_search(
                        real_items, miss_items, extract_items(site_type, detail_text)
                    )
                    result.update(
                        search_ok=(verdict == "ok"),
                        search_verdict=verdict,
                        search_hits=hits,
                        search_miss_count=len(miss_items),
                    )
            except Exception as exc:
                result["search_ok"] = False
                result["search_verdict"] = "unsupported"
                result["search_hits"] = 0
                result["search_error"] = f"{type(exc).__name__}: {exc}"[:100]

    try:
        attempt()
    except RETRY_ALL as first:
        time.sleep(RETRY_BACKOFF)
        try:
            attempt()
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"[:120]
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:120]
    return result


def merge_status(previous: dict, probe: dict) -> dict:
    history = list(previous.get("history", []))
    history.append(
        {"at": probe["at"], "alive": probe["alive"], "latency_ms": probe["latency_ms"]}
    )
    history = history[-HISTORY_KEEP:]

    fail_streak = previous.get("fail_streak", 0)
    ok_streak = previous.get("ok_streak", 0)
    alive = previous.get("alive", False)
    marked_down = fail_streak >= FAIL_LIMIT
    if probe["alive"]:
        fail_streak = 0
        ok_streak += 1
        if alive or not marked_down or ok_streak >= RECOVER_LIMIT:
            alive = True
    else:
        fail_streak += 1
        ok_streak = 0
        if fail_streak >= FAIL_LIMIT:
            alive = False

    recent = history[-10:]
    success_rate = sum(1 for item in recent if item["alive"]) / len(recent) if recent else 0.0
    if probe["alive"]:
        score = score_site(
            probe["latency_ms"],
            success_rate,
            probe["categories"],
            probe["sample_count"],
            probe["ratio_4k"],
            probe["search_ok"],
        )
    else:
        score = 0.0

    return {
        "alive": alive,
        "latency_ms_p50": probe["latency_ms"],
        "categories": probe["categories"],
        "sample_count": probe["sample_count"],
        "ratio_4k": probe["ratio_4k"],
        "search_ok": probe["search_ok"],
        "search_verdict": probe.get("search_verdict"),
        "search_hits": probe.get("search_hits", 0),
        "search_miss_count": probe.get("search_miss_count", 0),
        "search_error": probe.get("search_error", previous.get("search_error", "")),
        "last_search_at": probe.get("last_search_at"),
        "category_audit": previous.get("category_audit", {}),
        "score": score,
        "fail_streak": fail_streak,
        "ok_streak": ok_streak,
        "last_error": probe["error"],
        "history": history,
    }


def run(candidates_path: str, status_path: str, force_search: bool = False) -> dict:
    if common.install_doh_resolver():
        print(f"已启用 DoH 解析兜底：{common.DOH_ENDPOINT}")
    candidates = json.load(open(candidates_path, encoding="utf-8"))
    previous_all = {}
    if os.path.exists(status_path):
        previous_all = json.load(open(status_path, encoding="utf-8")).get("sites", {})

    probes = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {
            pool.submit(
                probe_one, item, previous_all.get(item["key"], {}), force_search
            ): item
            for item in candidates
            if item.get("enabled", True)
        }
        for future in as_completed(futures):
            probe = future.result()
            probes[probe["key"]] = probe

    sites = {}
    for item in candidates:
        key = item["key"]
        if key not in probes:
            continue
        sites[key] = merge_status(previous_all.get(key, {}), probes[key])

    status = {
        "last_run": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "sites": sites,
    }
    common.atomic_write(status_path, json.dumps(status, ensure_ascii=False, indent=2))
    return status


def main() -> None:
    parser = argparse.ArgumentParser(description="tvsource 点播探针")
    parser.add_argument("--candidates", default=DEFAULT_CANDIDATES)
    parser.add_argument("--status", default=DEFAULT_STATUS)
    parser.add_argument(
        "--force-search", action="store_true", help="忽略 7 天间隔，立即重测搜索能力"
    )
    args = parser.parse_args()

    started = time.time()
    status = run(args.candidates, args.status, args.force_search)
    sites = status["sites"]
    alive = sum(1 for site in sites.values() if site["alive"])
    selected = sum(1 for site in sites.values() if site["alive"] and site["score"] >= 60)
    print(
        f"探测完成：{alive}/{len(sites)} 存活，{selected} 个达入选分，"
        f"用时 {round(time.time() - started)}s -> {args.status}"
    )


if __name__ == "__main__":
    main()
