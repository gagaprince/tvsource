# -*- coding: utf-8 -*-
"""Independent parser for the public Wogg search and detail pages."""
import html
import json
import os
import re
import threading
import time
import urllib.parse

import common


BASE_URL = os.environ.get("TVSOURCE_WOGG_BASE", "https://www.wogg.net").rstrip("/")
SEARCH_TTL = 10 * 60
DETAIL_TTL = 60 * 60
SHARE_CHECK_TTL = 30 * 60
INVALID_SHARE_TTL = 6 * 60 * 60
QUARK_TOKEN_API = "https://drive-pc.quark.cn/1/clouddrive/share/sharepage/token"
QUARK_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) quark-cloud-drive/2.5.20 Chrome/100.0.4896.160 "
    "Electron/18.3.5.4-b478491100 Safari/537.36 Channel/pckk_other_ch"
)
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 "
    "Chrome/120 Mobile Safari/537.36"
)

SEARCH_ITEM_RE = re.compile(
    r'<div\b[^>]*class="[^"]*\bmodule-search-item\b[^"]*"[^>]*>', re.I
)
ROW_RE = re.compile(r'<div\b[^>]*class="[^"]*\bmodule-row-one\b[^"]*"[^>]*>', re.I)
TAG_ATTR_RE = re.compile(
    r'([:@\w-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', re.U
)
QUARK_URL_RE = re.compile(r"(?:https?:)?//pan\.quark\.cn/s/[A-Za-z0-9]+", re.I)


class WoggError(RuntimeError):
    pass


class InvalidShareError(WoggError):
    pass


class TTLCache:
    def __init__(self, max_entries=600):
        self.values = {}
        self.lock = threading.Lock()
        self.max_entries = max_entries

    def get(self, key):
        with self.lock:
            entry = self.values.get(key)
            if not entry:
                return None
            expires_at, value = entry
            if expires_at <= time.monotonic():
                self.values.pop(key, None)
                return None
            return value

    def set(self, key, value, ttl):
        with self.lock:
            if len(self.values) >= self.max_entries:
                self.values.pop(next(iter(self.values)), None)
            self.values[key] = (time.monotonic() + ttl, value)


search_cache = TTLCache()
detail_cache = TTLCache()
share_check_cache = TTLCache(1000)


def _attrs(tag):
    result = {}
    for match in TAG_ATTR_RE.finditer(tag):
        name = match.group(1).lower()
        value = next((part for part in match.groups()[1:] if part is not None), "")
        result[name] = html.unescape(value)
    return result


def _text(value):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def _blocks(pattern, value):
    matches = list(pattern.finditer(value))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(value)
        yield value[match.start():end]


def parse_search(value):
    items = []
    seen = set()
    for block in _blocks(SEARCH_ITEM_RE, value):
        detail_id = None
        title = ""
        for tag in re.findall(r"<a\b[^>]*>", block, re.I):
            attrs = _attrs(tag)
            href = attrs.get("href", "")
            match = re.search(r"/voddetail/(\d+)\.html", href)
            if not match:
                continue
            if detail_id is None:
                detail_id = int(match.group(1))
            candidate_title = attrs.get("title", "").strip()
            if candidate_title and not candidate_title.startswith("下载") and not title:
                title = candidate_title
        if detail_id is None or detail_id in seen:
            continue
        seen.add(detail_id)

        poster = ""
        for tag in re.findall(r"<img\b[^>]*>", block, re.I):
            attrs = _attrs(tag)
            poster = attrs.get("data-src") or attrs.get("src") or ""
            if poster:
                break
        if poster.startswith("//"):
            poster = "https:" + poster
        elif poster.startswith("/"):
            poster = BASE_URL + poster

        year_match = re.search(r">\s*((?:19|20)\d{2})\s*<", block)
        year = year_match.group(1) if year_match else ""
        status_match = re.search(r'class="video-serial"[^>]*>(.*?)</a>', block, re.S | re.I)
        status = _text(status_match.group(1)) if status_match else ""
        items.append(
            {
                "detail_id": detail_id,
                "title": title or f"玩偶哥哥 {detail_id}",
                "poster": poster,
                "year": year,
                "status": status,
            }
        )
    return items


def _passcode(block, url):
    parts = urllib.parse.urlsplit(html.unescape(url))
    query = urllib.parse.parse_qs(parts.query)
    for key in ("pwd", "password", "passcode", "pass_code"):
        if query.get(key):
            return query[key][0]
    match = re.search(
        r"(?:提取码|访问码|密码)\s*[:：=]?\s*([A-Za-z0-9]{4})",
        _text(block),
        re.I,
    )
    return match.group(1) if match else ""


def parse_detail(value):
    links = []
    seen = set()
    blocks = list(_blocks(ROW_RE, value))
    if not blocks:
        blocks = [value]
    for block in blocks:
        candidates = []
        for tag in re.findall(r"<a\b[^>]*>", block, re.I):
            attrs = _attrs(tag)
            candidates.extend(
                [attrs.get("data-clipboard-text", ""), attrs.get("href", "")]
            )
        candidates.extend(QUARK_URL_RE.findall(block))
        for candidate in candidates:
            candidate = html.unescape(str(candidate or "")).strip()
            match = QUARK_URL_RE.search(candidate)
            if not match:
                continue
            url = match.group(0)
            if url.startswith("//"):
                url = "https:" + url
            elif url.startswith("http://"):
                url = "https://" + url[len("http://"):]
            key = url.rstrip("/").lower()
            if key in seen:
                continue
            seen.add(key)
            links.append({"url": url, "passcode": _passcode(block, candidate)})
    return links


def _get(path, timeout):
    try:
        status, body, _ = common.http_get(
            BASE_URL + path,
            timeout=timeout,
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "User-Agent": USER_AGENT,
            },
        )
    except Exception as exc:
        raise WoggError(f"玩偶哥哥请求超时或中断：{type(exc).__name__}") from exc
    if status != 200:
        if status == 404:
            raise InvalidShareError("玩偶哥哥详情不存在")
        raise WoggError(f"玩偶哥哥 HTTP {status}")
    return body.decode("utf-8", "replace")


def search(keyword, page=1):
    cache_key = (keyword, page)
    cached = search_cache.get(cache_key)
    if cached is not None:
        return cached
    encoded_keyword = urllib.parse.quote(keyword, safe="")
    path = f"/index.php/vodsearch/{encoded_keyword}----------{page}---.html"
    text = _get(path, 12)
    items = parse_search(text)
    if not items and re.search(r"Just a moment|cf-challenge|安全验证", text, re.I):
        raise WoggError("玩偶哥哥当前触发了访问验证")
    pagecount = page + 1 if len(items) >= 20 else page
    result = {
        "page": page,
        "pagecount": pagecount,
        "items": items,
    }
    search_cache.set(cache_key, result, SEARCH_TTL)
    return result


def get_links(detail_id):
    cached = detail_cache.get(detail_id)
    if cached is None:
        text = _get(f"/voddetail/{int(detail_id)}.html", 12)
        cached = parse_detail(text)
        detail_cache.set(detail_id, cached, DETAIL_TTL if cached else 5 * 60)
    return cached


def _share_id(url):
    match = re.search(r"/s/([A-Za-z0-9_-]+)", url)
    return match.group(1) if match else ""


def check_share(link):
    share_id = _share_id(link["url"])
    passcode = str(link.get("passcode") or "")
    cache_key = (share_id, passcode)
    cached = share_check_cache.get(cache_key)
    if cached == "valid":
        return True
    if cached == "invalid":
        return False

    body = json.dumps(
        {
            "pwd_id": share_id,
            "passcode": passcode,
            "support_visit_limit_private_share": True,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    try:
        status, response_body, _, _ = common.http_request(
            QUARK_TOKEN_API + "?pr=ucpro&fr=pc&uc_param_str=",
            method="POST",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Referer": "https://pan.quark.cn/",
                "Origin": "https://pan.quark.cn",
                "User-Agent": QUARK_UA,
            },
            timeout=5,
        )
        payload = common.parse_lenient_json(response_body.decode("utf-8", "replace"))
    except Exception:
        return None

    data = payload.get("data") or {}
    if status == 200 and data.get("stoken"):
        share_check_cache.set(cache_key, "valid", SHARE_CHECK_TTL)
        return True

    message = str(payload.get("message") or "")
    invalid = bool(
        re.search(
            r"分享不存在|链接(?:已)?失效|分享(?:已)?(?:取消|失效|删除|过期)|"
            r"提取码(?:错误|不正确)|访问码(?:错误|不正确)|涉嫌违规",
            message,
            re.I,
        )
    )
    if invalid:
        share_check_cache.set(cache_key, "invalid", INVALID_SHARE_TTL)
        return False
    return None
def resolve_share(detail_id):
    cached = get_links(detail_id)
    if not cached:
        raise InvalidShareError("玩偶哥哥详情页没有可用的夸克分享")
    for link in cached[:4]:
        state = check_share(link)
        if state is not False:
            return link
    raise InvalidShareError("该详情页的夸克分享均已失效")
