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

RANK_DOUBAN = {
    "rank_movie": "movie_hot",
    "rank_tv": "tv_hot",
    "rank_variety": "show_hot",
    "rank_anime": "tv_animation",
}

DOUBAN_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
        "Mobile/15E148 Safari/604.1"
    ),
    "Referer": "https://m.douban.com/",
    "Accept": "application/json,text/plain,*/*",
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


def normalize_year(value):
    match = re.search(r"(?:19|20)\d{2}", str(value or ""))
    return match.group(0) if match else ""


def normalize_douban_item(raw, rank):
    title = rank_store.clean_text(raw.get("title"), 120)
    if not title:
        return None
    rating = raw.get("rating")
    if isinstance(rating, dict):
        rating = rating.get("value")
    try:
        rating_value = float(rating or 0)
    except (TypeError, ValueError):
        rating_value = 0
    card = rank_store.clean_text(raw.get("card_subtitle"), 500)
    card_parts = [part.strip() for part in card.split("/")]
    genres = ""
    if len(card_parts) >= 3 and normalize_year(card_parts[0]):
        genres = card_parts[2]
    remarks = []
    if rating_value > 0:
        remarks.append("{:.1f}分".format(rating_value))
    episodes = rank_store.clean_text(raw.get("episodes_info"), 40)
    if episodes:
        remarks.append(episodes)
    if genres:
        remarks.append(genres)
    pic = raw.get("pic") or raw.get("cover")
    if isinstance(pic, dict):
        pic = pic.get("large") or pic.get("normal") or pic.get("url")
    source_id = str(raw.get("id") or title)
    return {
        "id": "douban_{}".format(source_id),
        "title": title,
        "year": normalize_year(raw.get("year") or (card_parts[0] if card_parts else "")),
        "poster": normalize_cover(pic),
        "remarks": " · ".join(remarks)[:100],
        "description": rank_store.clean_text(raw.get("comment") or card, 2000),
        "rank": rank,
        "heat": "",
        "country": card_parts[1] if len(card_parts) > 1 else "",
        "source": "douban",
        "source_ref": source_id,
        "source_updated_at": rank_store.now_iso(),
    }


def fetch_douban(category, timeout=12):
    collection = RANK_DOUBAN[category]
    url = (
        "https://m.douban.com/rexxar/api/v2/subject_collection/"
        "{}/items?start=0&count=50".format(collection)
    )
    status, body, _ = common.http_get(url, timeout=timeout, headers=DOUBAN_HEADERS)
    if status != 200:
        raise RuntimeError("豆瓣榜单 HTTP {}".format(status))
    payload = common.parse_lenient_json(body.decode("utf-8", "replace"))
    raw_items = payload.get("subject_collection_items") if isinstance(payload, dict) else None
    if not isinstance(raw_items, list) or len(raw_items) < 10:
        raise RuntimeError("豆瓣榜单条目异常或为空")
    normalized = []
    seen = set()
    for raw in raw_items:
        item = normalize_douban_item(raw, len(normalized) + 1)
        if not item:
            continue
        key = (rank_store.title_key(item["title"]), item["year"])
        if key in seen:
            continue
        seen.add(key)
        normalized.append(item)
    if len(normalized) < 10:
        raise RuntimeError("豆瓣榜单有效条目不足")
    current_year = int(rank_store.now_iso()[:4])
    recent = [
        item for item in normalized
        if item["year"] and int(item["year"]) >= current_year - 1
    ]
    if len(recent) >= 10:
        normalized = recent
    for index, item in enumerate(normalized, start=1):
        item["rank"] = index
    return {"source": "douban_" + collection, "items": normalized}


def merge_douban_total(streams, limit=60):
    pattern = ["rank_movie", "rank_tv", "rank_movie", "rank_tv", "rank_variety", "rank_movie", "rank_tv", "rank_anime"]
    positions = {category: 0 for category in RANK_DOUBAN}
    merged = []
    seen = set()
    while len(merged) < limit:
        added = False
        for category in pattern:
            items = streams.get(category) or []
            position = positions[category]
            if position >= len(items):
                continue
            raw_item = items[position]
            positions[category] = position + 1
            added = True
            title_key = rank_store.title_key(raw_item["title"])
            if not title_key or title_key in seen:
                continue
            seen.add(title_key)
            item = dict(raw_item)
            item["rank"] = len(merged) + 1
            merged.append(item)
            if len(merged) >= limit:
                break
        if not added:
            break
    if len(merged) < 10:
        raise RuntimeError("豆瓣综合榜有效条目不足")
    return merged


def fetch_douban_total(timeout=12):
    streams = {}
    errors = []

    def fetch(category):
        return category, fetch_douban(category, timeout=timeout)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fetch, category) for category in RANK_DOUBAN]
        for future in concurrent.futures.as_completed(futures):
            try:
                category, result = future.result()
                streams[category] = result["items"]
            except Exception as exc:
                errors.append("{}: {}".format(type(exc).__name__, exc))
    if not any(streams.get(category) for category in ("rank_movie", "rank_tv")):
        raise RuntimeError("豆瓣综合榜缺少电影和剧集来源：" + ";".join(errors[:2]))
    items = merge_douban_total(streams)
    warnings = "；".join(errors[:3])
    return {"source": "douban_mix", "items": items, "warning": warnings}


def fetch_rank(category, timeout=12):
    if category == "rank_short":
        return fetch_short_from_cms()
    if category == "rank_cn_anime":
        return fetch_cn_anime()
    if category == "rank_total":
        try:
            return fetch_douban_total(timeout=timeout)
        except Exception as douban_exc:
            try:
                result = fetch_360(category, timeout=timeout)
            except Exception as fallback_exc:
                raise RuntimeError("豆瓣：{}；360：{}".format(douban_exc, fallback_exc))
            result["warning"] = "豆瓣综合榜失败：{}".format(douban_exc)
            return result
    if category in RANK_DOUBAN:
        try:
            return fetch_douban(category, timeout=timeout)
        except Exception as douban_exc:
            try:
                result = fetch_360(category, timeout=timeout)
            except Exception as fallback_exc:
                raise RuntimeError("豆瓣：{}；360：{}".format(douban_exc, fallback_exc))
            result["warning"] = "豆瓣榜单失败：{}".format(douban_exc)
            return result
    return fetch_360(category, timeout=timeout)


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


def _category_with_keywords(record, keywords):
    _, state = record
    audit = state.get("category_audit") or {}
    candidates = []
    for category in audit.get("categories") or []:
        name = str(category.get("name") or "")
        if not category.get("eligible") or not any(word in name for word in keywords):
            continue
        if any(word in name for word in ("擦边", "福利", "成人")):
            continue
        if category.get("id") is None:
            continue
        candidates.append(category)
    if not candidates:
        return None
    return max(candidates, key=lambda item: int(item.get("total") or item.get("page_count") or 0))


def _short_category(record):
    return _category_with_keywords(record, ("短剧",))


def _cn_anime_category(record):
    return _category_with_keywords(record, ("国漫", "国产动漫", "国产动画"))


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
        "year": normalize_year(raw.get("vod_year") or raw.get("year")),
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


def fetch_cms_collection(kind="short", records=None, max_sites=6):
    if kind == "cn_anime":
        category_selector = _cn_anime_category
        label = "国漫"
    else:
        category_selector = _short_category
        label = "短剧"
    records = records if records is not None else load_selected_records()
    jobs = []
    for item, state in records:
        category = category_selector((item, state))
        if category:
            jobs.append((item, category))
    jobs.sort(
        key=lambda pair: int(pair[1].get("total") or pair[1].get("page_count") or 0),
        reverse=True,
    )
    jobs = jobs[:max_sites]
    if not jobs:
        raise RuntimeError("入选 CMS 没有可用的{}分类".format(label))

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
        raise RuntimeError("所有 CMS {}来源均失败：".format(label) + ",".join(errors[:4]))
    current_year = int(rank_store.now_iso()[:4])
    for _, _, items in streams:
        items.sort(
            key=lambda video: (
                1 if video.get("year") and int(video["year"]) >= current_year - 1 else 0,
                int(re.sub(r"\D", "", video.get("heat") or "0") or 0),
            ),
            reverse=True,
        )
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
    merged.sort(
        key=lambda video: 0 if video.get("year") and int(video["year"]) >= current_year - 1 else 1
    )
    for index, video in enumerate(merged, start=1):
        video["rank"] = index
    if len(merged) < 5:
        raise RuntimeError("CMS {}有效结果不足".format(label))
    return {"source": "cms_" + kind, "items": merged, "errors": errors}


def fetch_short_from_cms(records=None, max_sites=6):
    result = fetch_cms_collection("short", records, max_sites)
    result["source"] = "cms_fallback"
    return result


def fetch_cn_anime_from_cms(records=None, max_sites=6):
    return fetch_cms_collection("cn_anime", records, max_sites)


def is_chinese_anime(item):
    country = str(item.get("country") or "")
    return any(word in country for word in ("中国大陆", "中国香港", "中国台湾", "中国"))


def fetch_cn_anime(timeout=12):
    douban_items = []
    errors = []
    try:
        result = fetch_douban("rank_anime", timeout=timeout)
        douban_items = [item for item in result["items"] if is_chinese_anime(item)]
    except Exception as exc:
        errors.append("豆瓣：{}".format(exc))
    cms_items = []
    cms_source = ""
    try:
        result = fetch_cn_anime_from_cms()
        cms_items = result["items"]
        cms_source = result["source"]
    except Exception as exc:
        errors.append("CMS：{}".format(exc))
    if not douban_items and not cms_items:
        raise RuntimeError("；".join(errors) or "国漫来源为空")
    merged = []
    seen = set()
    for item in douban_items + cms_items:
        title_key = rank_store.title_key(item["title"])
        if not title_key or title_key in seen:
            continue
        seen.add(title_key)
        video = dict(item)
        video["rank"] = len(merged) + 1
        merged.append(video)
        if len(merged) >= 50:
            break
    if len(merged) < 5:
        raise RuntimeError("国漫有效结果不足：" + "；".join(errors))
    sources = []
    if douban_items:
        sources.append("douban_cn_animation")
    if cms_items:
        sources.append(cms_source or "cms_cn_anime")
    return {
        "source": "+".join(sources),
        "items": merged,
        "warning": "；".join(errors[:2]),
    }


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
