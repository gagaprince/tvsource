# -*- coding: utf-8 -*-
"""审计 CMS 分类是否真的有内容，并把结果写入 vod_status.json。

TVBox 的 categories 配置按“分类名称”过滤，不能增加分类。本脚本请求每个
分类的第一页，记录总数与首屏条数；生成配置时只保留完整审计通过的站点。
"""
import argparse
import datetime as dt
import html
import json
import os
import random
import re
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_config
import common
import probe_vod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CANDIDATES = os.path.join(ROOT, "sources", "vod_candidates.json")
DEFAULT_STATUS = os.path.join(ROOT, "sources", "vod_status.json")

MIN_TOTAL = 20
MAX_WORKERS = 6
ADULT_TERMS = (
    "理论片", "伦理片", "擦边", "成人", "福利", "色情", "情色", "三级",
    "无码", "有码", "里番", "自拍", "偷拍", "激情", "诱惑", "写真",
)
SHOPPING_TERMS = ("购物", "商城", "带货", "广告")


def blocked_category(name: str) -> bool:
    return any(term in name for term in ADULT_TERMS + SHOPPING_TERMS)


def _as_int(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_categories(site_type: int, text: str):
    """返回 [{"id": "...", "name": "..."}]，保持接口中的原始顺序。"""
    if site_type == 0 or common.looks_like_xml(text):
        categories = []
        pattern = re.compile(r"<(?:ty|type)\b([^>]*)>(.*?)</(?:ty|type)>", re.S | re.I)
        for attributes, raw_name in pattern.findall(text):
            id_match = re.search(r"\bid=[\"']([^\"']+)[\"']", attributes, re.I)
            if not id_match:
                continue
            name = html.unescape(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", raw_name)).strip()
            categories.append({"id": id_match.group(1), "name": name})
        return categories

    data = common.parse_lenient_json(text)
    return [
        {"id": str(item.get("type_id", "")), "name": str(item.get("type_name", "")).strip()}
        for item in (data.get("class") or [])
        if item.get("type_id") is not None and item.get("type_name")
    ]


def parse_category_page(site_type: int, text: str):
    """返回 (首屏条数, 总数, 总页数)。"""
    if site_type == 0 or common.looks_like_xml(text):
        item_count = text.count("<video>")
        list_match = re.search(r"<list\b([^>]*)>", text, re.I)
        attributes = list_match.group(1) if list_match else ""

        def xml_number(attribute: str) -> int:
            match = re.search(attribute + r"=[\"'](\d+)[\"']", attributes, re.I)
            return int(match.group(1)) if match else 0

        total = xml_number("recordcount") or item_count
        page_count = xml_number("pagecount")
        return item_count, total, page_count

    data = common.parse_lenient_json(text)
    items = data.get("list") or []
    item_count = len(items)
    total = _as_int(data.get("total"), item_count)
    page_count = _as_int(data.get("pagecount"), 0)
    return item_count, total, page_count


def audit_category(item: dict, category: dict, min_total: int):
    site_type = item["type"]
    action = "videolist" if site_type == 0 else "detail"
    query = urllib.parse.urlencode({"ac": action, "t": category["id"], "pg": 1})
    url = probe_vod.join_api(item["api"], query)
    last_error = ""
    time.sleep(random.uniform(0.02, 0.08))

    for attempt in range(2):
        try:
            status, body, elapsed = common.http_get(url, timeout=12)
            probe_vod.ensure_ok(status, f"category {category['id']}")
            text = body.decode("utf-8", "replace")
            item_count, total, page_count = parse_category_page(site_type, text)
            eligible = (
                item_count > 0
                and total >= min_total
                and not blocked_category(category["name"])
            )
            return {
                "id": category["id"],
                "name": category["name"],
                "item_count": item_count,
                "total": total,
                "page_count": page_count,
                "latency_ms": elapsed,
                "eligible": eligible,
                "error": "",
            }
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"[:160]
            if attempt == 0:
                time.sleep(0.6)

    return {
        "id": category["id"],
        "name": category["name"],
        "item_count": 0,
        "total": 0,
        "page_count": 0,
        "latency_ms": None,
        "eligible": False,
        "error": last_error,
    }


def audit_site(item: dict, min_total: int = MIN_TOTAL):
    result = {
        "audited_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "complete": False,
        "min_total": min_total,
        "valid_count": 0,
        "categories": [],
        "error": "",
    }
    try:
        status, body, _ = common.http_get(probe_vod.join_api(item["api"], "ac=list"), timeout=12)
        probe_vod.ensure_ok(status, "ac=list")
        categories = parse_categories(item["type"], body.decode("utf-8", "replace"))
        if not categories:
            result["error"] = "分类清单为空或无法解析"
            return result
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:160]
        return result

    with ThreadPoolExecutor(max_workers=6) as pool:
        result["categories"] = list(
            pool.map(lambda category: audit_category(item, category, min_total), categories)
        )

    failures = sum(1 for category in result["categories"] if category["error"])
    valid_names = []
    for category in result["categories"]:
        if category["eligible"] and category["name"] not in valid_names:
            valid_names.append(category["name"])
    result["valid_count"] = len(valid_names)
    result["complete"] = failures == 0 and bool(result["categories"])
    if failures:
        result["error"] = f"{failures} 个分类请求失败，本轮不应用白名单"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="审计 CMS 分类内容")
    parser.add_argument("--candidates", default=DEFAULT_CANDIDATES)
    parser.add_argument("--status", default=DEFAULT_STATUS)
    parser.add_argument("--key", action="append", default=[], help="只审计指定 key，可重复")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--min-total", type=int, default=MIN_TOTAL)
    args = parser.parse_args()

    if common.install_doh_resolver():
        print(f"已启用 DoH 解析兜底：{common.DOH_ENDPOINT}")
    candidates = json.load(open(args.candidates, encoding="utf-8"))
    status_document = json.load(open(args.status, encoding="utf-8"))
    status_sites = status_document.get("sites", {})
    selected = build_config.select_sites(candidates, status_sites)
    if args.key:
        all_candidates = {item["key"]: item for item in candidates}
        by_key = {}
        for key in args.key:
            if key not in all_candidates:
                raise SystemExit(f"未知站点 key：{key}")
            by_key[key] = all_candidates[key]
    else:
        by_key = {item["key"]: item for item, _ in selected}

    if not by_key:
        raise SystemExit("没有可审计的站点")

    audits = {}
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {
            pool.submit(audit_site, item, args.min_total): key
            for key, item in by_key.items()
        }
        for future in as_completed(futures):
            key = futures[future]
            try:
                audits[key] = future.result()
            except Exception as exc:
                audits[key] = {
                    "complete": False,
                    "valid_count": 0,
                    "categories": [],
                    "error": f"{type(exc).__name__}: {exc}"[:160],
                }

    for key, audit in audits.items():
        previous = status_sites.get(key, {}).get("category_audit", {})
        if not audit["complete"] and previous.get("complete"):
            status_sites[key]["category_audit"] = previous
        else:
            status_sites[key]["category_audit"] = audit
        print(
            f"{key}: {'完成' if audit['complete'] else '未完成'}，"
            f"{audit['valid_count']} 个有效分类 {audit['error']}"
        )

    status_document["last_category_audit"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    common.atomic_write(args.status, json.dumps(status_document, ensure_ascii=False, indent=2))
    print(f"已写入 {args.status}")


if __name__ == "__main__":
    main()
