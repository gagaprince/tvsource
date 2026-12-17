# -*- coding: utf-8 -*-
"""Small MacCMS JSON/XML parser used only by the adult pipeline."""

import hashlib
import html
import re
import urllib.parse

import common


class UpstreamError(RuntimeError):
    pass


def join_api(api, query):
    separator = "&" if "?" in api else "?"
    return api + separator + query


def ensure_ok(status, stage):
    if status == 200:
        return
    raise UpstreamError("%s HTTP %s" % (stage, status))


def is_xml(site_type, text):
    return site_type == 0 or common.looks_like_xml(text)


def parse_categories(site_type, text):
    if is_xml(site_type, text):
        categories = []
        pattern = re.compile(r"<(?:ty|type)\b([^>]*)>(.*?)</(?:ty|type)>", re.S | re.I)
        for attributes, raw_name in pattern.findall(text):
            match = re.search(r"\bid=[\"']([^\"']+)[\"']", attributes, re.I)
            if not match:
                continue
            name = html.unescape(
                re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", raw_name)
            ).strip()
            if name:
                categories.append({"id": match.group(1), "name": name})
        return categories

    data = common.parse_json(text)
    return [
        {"id": str(item.get("type_id", "")), "name": str(item.get("type_name", "")).strip()}
        for item in data.get("class") or []
        if item.get("type_id") is not None and item.get("type_name")
    ]


def category_signature(categories):
    normalized = [[item["id"], item["name"]] for item in categories]
    import json
    encoded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_listing(site_type, text):
    if is_xml(site_type, text):
        blocks = re.findall(r"<video\b[^>]*>(.*?)</video>", text, re.S | re.I)
        item_count = len(blocks) or len(re.findall(r"<video\b", text, re.I))
        list_match = re.search(r"<list\b([^>]*)>", text, re.I)
        attributes = list_match.group(1) if list_match else ""

        def xml_number(name):
            match = re.search(name + r"=[\"'](\d+)[\"']", attributes, re.I)
            return int(match.group(1)) if match else 0

        total = xml_number("recordcount") or item_count
        page_count = xml_number("pagecount")
        play_fields = 0
        for block in blocks:
            if re.search(r"<vod_play_url\b|<dl\b|<dd\b|<play\b", block, re.I):
                play_fields += 1
        return {
            "item_count": item_count,
            "total": total,
            "page_count": page_count,
            "play_fields": play_fields,
        }

    data = common.parse_json(text)
    items = data.get("list") or []
    play_fields = 0
    for item in items:
        if str(item.get("vod_play_url") or item.get("vod_play_from") or "").strip():
            play_fields += 1
    return {
        "item_count": len(items),
        "total": _as_int(data.get("total"), len(items)),
        "page_count": _as_int(data.get("pagecount"), 0),
        "play_fields": play_fields,
    }


def detail_url(api, site_type, category_id=None, page=1):
    action = "videolist" if site_type == 0 else "detail"
    query = {"ac": action, "pg": str(page)}
    if category_id is not None:
        query["t"] = str(category_id)
    return join_api(api, urllib.parse.urlencode(query))
