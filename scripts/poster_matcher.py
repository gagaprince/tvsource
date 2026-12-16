# -*- coding: utf-8 -*-
"""Use public CMS artwork for cloud-drive search results."""
import os
import re
import threading
import time
import urllib.parse

import common


POSTER_API = os.environ.get(
    "TVSOURCE_POSTER_API", "https://www.huyaapi.com/api.php/provide/vod/"
).rstrip("/")
REQUEST_TIMEOUT = 1.5
POSITIVE_TTL = 6 * 60 * 60
NEGATIVE_TTL = 10 * 60
FAILURE_TTL = 60

YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
SPECIAL_RE = re.compile(r"特别(?:篇|版)|番外|花絮|预告|彩蛋")
SEASON_RANGE_RE = re.compile(
    r"(?:全|共)?\s*第?\s*\d{1,2}\s*[-~至—]\s*\d{1,2}\s*季", re.I
)
SEASON_RES = [
    re.compile(r"第\s*([0-9]{1,2}|[一二三四五六七八九十]{1,3})\s*季"),
    re.compile(r"\b(?:season|series)\s*0?([0-9]{1,2})\b", re.I),
    re.compile(r"\bS0?([0-9]{1,2})\b", re.I),
]
TRAILING_SEASON_RE = re.compile(
    r"(?<![\d.])([2-9])(?=\s*(?:$|[.\-_【】\[\]()（）]|(?:19|20)\d{2}|4k|8k|1080p|2160p))",
    re.I,
)
NOISE_RES = [
    re.compile(
        r"(?:2160p|1080p|720p|576p|480p|4k|8k|uhd|hdr10?|web-dl|webrip|hd|"
        r"bluray|bdrip|remux|h26[45]|hevc|aac|dolby|atmos)",
        re.I,
    ),
    re.compile(
        r"(?:国语|粤语|原声|中字|字幕|内嵌|外挂|蓝光|高清|超清|完整版|"
        r"未删减|无删减|抢先版|枪版|弹幕|更新中|连载中|完结)"
    ),
    re.compile(r"第\s*\d{1,4}(?:\s*[-~至]\s*\d{1,4})?\s*[集话期]"),
    re.compile(r"(?:全|更新至|更至)\s*\d{1,4}\s*[集话期]?"),
    re.compile(r"\b(?:ep|e)\s*\d{1,4}(?:\s*[-~]\s*\d{1,4})?\b", re.I),
    re.compile(r"\d+(?:\.\d+)?\s*(?:tb|gb|mb)", re.I),
]

CN_NUMBERS = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "十一": 11,
    "十二": 12,
}


class TTLCache:
    def __init__(self, max_entries=1200):
        self.max_entries = max_entries
        self.values = {}
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            entry = self.values.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= time.monotonic():
                self.values.pop(key, None)
                return None
            return value

    def set(self, key, value, ttl):
        with self.lock:
            if len(self.values) >= self.max_entries:
                now = time.monotonic()
                for old_key, entry in list(self.values.items()):
                    if entry[0] <= now:
                        self.values.pop(old_key, None)
            if len(self.values) >= self.max_entries:
                self.values.pop(next(iter(self.values)), None)
            self.values[key] = (time.monotonic() + ttl, value)

    def clear(self):
        with self.lock:
            self.values.clear()


candidate_cache = TTLCache(500)
match_cache = TTLCache(1500)
request_slots = threading.BoundedSemaphore(2)


def normalize(value):
    return re.sub(r"[\W_]+", "", str(value or "").lower(), flags=re.UNICODE)


def _season_number(value):
    value = str(value or "")
    if value.isdigit():
        return int(value)
    return CN_NUMBERS.get(value)


def parse_title(value):
    text = str(value or "")
    season = None
    season_range = SEASON_RANGE_RE.search(text)
    if season_range:
        season = 0
        text = SEASON_RANGE_RE.sub(" ", text)
    else:
        for pattern in SEASON_RES:
            match = pattern.search(text)
            if match:
                season = _season_number(match.group(1))
                break
        for pattern in SEASON_RES:
            text = pattern.sub(" ", text)
        trailing = TRAILING_SEASON_RE.search(text)
        if trailing:
            if season is None:
                season = int(trailing.group(1))
            text = TRAILING_SEASON_RE.sub(" ", text)

    year_match = YEAR_RE.search(text)
    year = int(year_match.group(1)) if year_match else None
    special = bool(SPECIAL_RE.search(text))
    text = re.sub(r"特别(?:篇|版)", "特别", text)
    text = YEAR_RE.sub(" ", text)
    for pattern in NOISE_RES:
        text = pattern.sub(" ", text)
    return normalize(text), season, year, special


def _candidate_year(candidate):
    year = YEAR_RE.search(str(candidate.get("year") or ""))
    if year:
        return int(year.group(1))
    return parse_title(candidate.get("name"))[2]


def _safe_poster_url(value):
    value = str(value or "").strip()
    if value.startswith("//"):
        value = "https:" + value
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    return value


def get_candidates(keyword):
    cache_key = normalize(keyword)
    cached = candidate_cache.get(cache_key)
    if cached is not None:
        return cached
    if not POSTER_API or not request_slots.acquire(timeout=0.25):
        return []
    try:
        query = urllib.parse.urlencode({"ac": "detail", "wd": keyword})
        separator = "&" if "?" in POSTER_API else "?"
        status, body, _ = common.http_get(
            POSTER_API + separator + query,
            timeout=REQUEST_TIMEOUT,
            headers={"Accept": "application/json"},
        )
        if status != 200:
            candidate_cache.set(cache_key, [], FAILURE_TTL)
            return []
        payload = common.parse_lenient_json(body.decode("utf-8", "replace"))
        candidates = []
        for item in payload.get("list") or []:
            poster = _safe_poster_url(item.get("vod_pic"))
            name = str(item.get("vod_name") or "").strip()
            if not poster or not name:
                continue
            candidates.append(
                {
                    "name": name,
                    "year": str(item.get("vod_year") or ""),
                    "poster": poster,
                }
            )
        candidate_cache.set(cache_key, candidates, POSITIVE_TTL if candidates else NEGATIVE_TTL)
        return candidates
    except Exception:
        candidate_cache.set(cache_key, [], FAILURE_TTL)
        return []
    finally:
        request_slots.release()


def match_poster(title, context, candidates):
    title_key = normalize(title)
    context_key = normalize(context)
    cache_key = (title_key, context_key)
    cached = match_cache.get(cache_key)
    if cached is not None:
        return cached or None

    target_core, target_season, target_year, target_special = parse_title(title)
    _, context_season, context_year, _ = parse_title(context)
    if target_season is None:
        target_season = context_season
    if target_year is None:
        target_year = context_year

    selected = None
    best_score = -1
    for candidate in candidates:
        candidate_name = candidate.get("name") or ""
        core, season, name_year, special = parse_title(candidate_name)
        if not target_core or core != target_core or special != target_special:
            continue
        candidate_year = _candidate_year(candidate) or name_year
        if target_year and candidate_year and target_year != candidate_year:
            continue
        if target_season is not None:
            if season != target_season:
                continue
        elif season is not None:
            if season != 1:
                continue

        score = 100
        if target_season is not None and season == target_season:
            score += 20
        if target_year and candidate_year == target_year:
            score += 10
        if title_key == normalize(candidate_name):
            score += 5
        if score > best_score:
            best_score = score
            selected = candidate.get("poster") or ""

    match_cache.set(cache_key, selected or "", POSITIVE_TTL if selected else NEGATIVE_TTL)
    return selected or None


def apply_posters(videos, keyword, fallback_url):
    for video in videos:
        if not video.get("vod_pic"):
            video["vod_pic"] = fallback_url
    if not videos or not POSTER_API:
        return
    try:
        candidates = get_candidates(keyword)
    except Exception:
        return
    if not candidates:
        return
    for video in videos:
        current = video.get("vod_pic") or ""
        if current and current != fallback_url:
            continue
        poster = match_poster(video.get("vod_name") or "", keyword, candidates)
        if poster:
            video["vod_pic"] = poster


def clear_cache():
    candidate_cache.clear()
    match_cache.clear()
