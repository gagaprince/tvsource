# -*- coding: utf-8 -*-
"""第三方公开榜单与 CMS 搜索辅助。"""
import concurrent.futures
import json
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET

import build_config
import common
import probe_vod
import rank_store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CANDIDATES = os.path.join(ROOT, "sources", "vod_candidates.json")
DEFAULT_STATUS = os.path.join(ROOT, "sources", "vod_status.json")

RANK_360 = {
    "rank_total": (1, "360_total"),
    "rank_movie": (2, "360_movie"),
    "rank_tv": (3, "360_tv"),
    "rank_variety": (4, "360_variety"),
    "rank_anime": (5, "360_anime"),
}


def _heat_text(pv):
    text = re.sub(r"[^\d]", "", str(pv or ""))
    if not text:
        return ""
    value = int(text)
    if value >= 10000:
        return "{:.1f}万热度".format(value / 10000).replace(".0万", "万")
    return "{}热度".format(value)


def normalize_cover(url):
    cover = str(url or "").strip()
    if cover.startswith("//"):
        cover = "https:" + cover
    if cover.startswith("/") and not cover.startswith("//"):
        return cover
    parsed = urllib.parse.urlsplit(cover)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    return cover.rstrip(".") if cover.endswith(".") else cover


def normalize_360_item(raw, rank):
    title = rank_store.clean_text(raw.get("title"), 120)
    if not title:
        return None
    remarks = []
    heat = _heat_text(raw.get("pv"))
    if heat:
        remarks.append(heat)
    elif raw.get("upinfo"):
        remarks.append(rank_store.clean_text(raw.get("upinfo"), 40))
    score = rank_store.clean_text(raw.get("doubanscore"), 10)
    if score:
        remarks.append(score + "分")
    source_id = str(raw.get("ent_id") or raw.get("id") or title)
    return {
        "id": "360_{}_{}".format(raw.get("cat") or "rank", source_id),
        "title": title,
        "year": rank_store.clean_text(str(raw.get("pubdate") or "")[:4], 16),
        "poster": normalize_cover(raw.get("cover")),
        "remarks": " · ".join(remarks),
        "description": rank_store.clean_text(raw.get("description") or raw.get("comment"), 2000),
        "rank": rank,
        "heat": rank_store.clean_text(raw.get("pv"), 30),
        "source": "360",
        "source_ref": source_id,
        "source_updated_at": rank_store.now_iso(),
    }


def fetch_360(category, timeout=12):
    cat, source = RANK_360[category]
    url = "https://api.web.360kan.com/v1/rank?cat={}".format(cat)
    status, body, _ = common.http_get(
        url,
        timeout=timeout,
        headers={
            "Referer": "https://www.360kan.com/rank/general",
            "Accept": "application/json,text/plain,*/*",
        },
    )
    if status != 200:
        raise RuntimeError("360 榜单 HTTP {}".format(status))
    payload = common.parse_lenient_json(body.decode("utf-8", "replace"))
    raw_items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_items, list) or len(raw_items) < 10:
        raise RuntimeError("360 榜单条目异常或为空")
    items = []
    seen = set()
    for index, raw in enumerate(raw_items[:50], start=1):
        item = normalize_360_item(raw, index)
        if not item:
            continue
        key = (rank_store.title_key(item["title"]), item["year"])
        if key in seen:
            continue
        seen.add(key)
        item["rank"] = len(items) + 1
        items.append(item)
    if len(items) < 10:
        raise RuntimeError("360 榜单有效条目不足")
    return {"source": source, "items": items}


def parse_vod_list(site_type, text):
    if site_type != 0 and not common.looks_like_xml(text):
        payload = common.parse_lenient_json(text)
        items = payload.get("list") or []
        return [dict(item) for item in items if isinstance(item, dict)]
    root = ET.fromstring(text)
    result = []
    for video in root.findall(".//video"):
        item = {}
        for child in list(video):
            item[child.tag] = "".join(child.itertext()).strip()
        result.append(item)
    return result


def request_vod_list(api, site_type, params, timeout=8):
    query = urllib.parse.urlencode(params)
    status, body, _ = common.http_get(
        probe_vod.join_api(api, query), timeout=timeout, headers={"Accept": "application/json,text/xml,*/*"}
    )
    if status != 200:
        raise RuntimeError("CMS HTTP {}".format(status))
    return parse_vod_list(site_type, body.decode("utf-8", "replace"))


def load_selected_records(candidates_path=DEFAULT_CANDIDATES, status_path=DEFAULT_STATUS):
    with open(candidates_path, encoding="utf-8") as handle:
        candidates = json.load(handle)
    with open(status_path, encoding="utf-8") as handle:
        statuses = json.load(handle).get("sites", {})
    return build_config.select_sites(candidates, statuses)


def _short_category(record):
    _, state = record
    audit = state.get("category_audit") or {}
    candidates = []
    for category in audit.get("categories") or []:
        name = str(category.get("name") or "")
        if not category.get("eligible") or "短剧" not in name:
            continue
        if any(word in name for word in ("擦边", "福利", "成人")):
            continue
        if category.get("id") is None:
            continue
        candidates.append(category)
    if not candidates:
        return None
    return max(candidates, key=lambda item: int(item.get("total") or item.get("page_count") or 0))


def normalize_cms_item(raw, site_key, site_name, source="cms_fallback"):
    title = rank_store.clean_text(raw.get("vod_name") or raw.get("name"), 120)
    if not title:
        return None
    remarks = rank_store.clean_text(raw.get("vod_remarks") or raw.get("note"), 60)
    if not remarks:
        remarks = site_name
    return {
        "id": "cms_{}_{}".format(site_key, raw.get("vod_id") or title),
        "title": title,
        "year": rank_store.clean_text(raw.get("vod_year") or raw.get("year"), 16),
        "poster": normalize_cover(raw.get("vod_pic") or raw.get("pic")),
        "remarks": remarks,
        "description": rank_store.clean_text(
            raw.get("vod_content") or raw.get("content") or raw.get("vod_blurb"), 2000
        ),
        "rank": None,
        "heat": rank_store.clean_text(raw.get("vod_hits_day") or raw.get("vod_hits") or "", 30),
        "source": source,
        "source_ref": str(raw.get("vod_id") or ""),
        "source_site": site_key,
        "source_site_name": site_name,
        "source_updated_at": rank_store.now_iso(),
    }


def fetch_short_from_cms(records=None, max_sites=6):
    records = records if records is not None else load_selected_records()
    jobs = []
    for item, state in records:
        category = _short_category((item, state))
        if category:
            jobs.append((item, category))
    jobs.sort(
        key=lambda pair: int(pair[1].get("total") or pair[1].get("page_count") or 0),
        reverse=True,
    )
    jobs = jobs[:max_sites]
    if not jobs:
        raise RuntimeError("入选 CMS 没有可用的短剧分类")

    def fetch(job):
        item, category = job
        action = "videolist" if item["type"] == 0 else "detail"
        raw_items = request_vod_list(
            item["api"],
            item["type"],
            {"ac": action, "t": category["id"], "pg": 1, "by": "hits"},
            timeout=10,
        )
        normalized = []
        for raw in raw_items:
            video = normalize_cms_item(raw, item["key"], item["name"])
            if video:
                normalized.append(video)
        return item["key"], item["name"], normalized

    streams = []
    errors = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(2, len(jobs))) as pool:
        futures = [pool.submit(fetch, job) for job in jobs]
        for future in concurrent.futures.as_completed(futures):
            try:
                streams.append(future.result())
            except Exception as exc:
                errors.append(type(exc).__name__)
    if not streams:
        raise RuntimeError("所有 CMS 短剧来源均失败：" + ",".join(errors[:4]))
    for _, _, items in streams:
        items.sort(key=lambda video: int(re.sub(r"\D", "", video.get("heat") or "0") or 0), reverse=True)
    merged = []
    seen = set()
    index = 0
    while len(merged) < 50:
        added = False
        for site_key, site_name, items in streams:
            if index >= len(items):
                continue
            video = dict(items[index])
            index += 1
            added = True
            key = (rank_store.title_key(video["title"]), video["year"])
            if key in seen:
                continue
            seen.add(key)
            video["rank"] = len(merged) + 1
            video["remarks"] = "{} · {}".format(site_name, video["remarks"])[:80]
            merged.append(video)
            if len(merged) >= 50:
                break
        if not added or all(index >= len(items) for _, _, items in streams):
            break
    if len(merged) < 5:
        raise RuntimeError("CMS 短剧有效结果不足")
    return {"source": "cms_fallback", "items": merged, "errors": errors}


def search_cms(keyword, site_keys=None, limit_per_site=8):
    keyword = rank_store.clean_text(keyword, 100)
    if not keyword:
        raise ValueError("请输入搜索词")
    records = [
        (item, state)
        for item, state in load_selected_records()
        if state.get("search_ok")
    ]
    requested = set(site_keys or [])
    if requested:
        records = [record for record in records if record[0]["key"] in requested]
    records = records[:5] if not requested else records[:8]
    if not records:
        return []

    def search(record):
        item, _ = record
        raw_items = request_vod_list(
            item["api"],
            item["type"],
            {"wd": keyword, "quick": "false", "extend": ""},
            timeout=4,
        )
        videos = []
        for raw in raw_items[:limit_per_site]:
            video = normalize_cms_item(raw, item["key"], item["name"], source="cms_search")
            if video:
                videos.append(video)
        return {"key": item["key"], "name": item["name"], "items": videos, "error": ""}

    groups = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(records)) as pool:
        futures = {pool.submit(search, record): record for record in records}
        for future in concurrent.futures.as_completed(futures):
            item, _ = futures[future]
            try:
                groups.append(future.result())
            except Exception as exc:
                groups.append(
                    {"key": item["key"], "name": item["name"], "items": [], "error": type(exc).__name__}
                )
    groups.sort(key=lambda group: group["name"])
    return groups
