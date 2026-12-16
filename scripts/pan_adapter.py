# -*- coding: utf-8 -*-
"""把公开网盘搜索结果转换为 TVBox type=1 搜索/详情接口。

仅在用户打开某个搜索结果时解析分享链接；不做批量转存，不存储网盘账号，
也不代理视频流量。上游不可用时返回明确错误，不伪造空结果。
"""
import base64
import json
import os
import re
import threading
import time
import urllib.parse

import common
import poster_matcher
import wogg_adapter

UPSTREAM = os.environ.get("TVSOURCE_SOPAN_API", "https://so.wpso.fans").rstrip("/")
SEARCH_TTL_SECONDS = 10 * 60
RESOLVE_TTL_SECONDS = 60 * 60
INVALID_TTL_SECONDS = 7 * 24 * 60 * 60
VALID_CHECK_TTL_SECONDS = 30 * 60
DATA_DIR = os.environ.get(
    "TVSOURCE_DATA_DIR",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"),
)
HEALTH_PATH = os.path.join(DATA_DIR, "pan_link_health.json")

DRIVE_LABELS = {
    "quark": "夸克网盘",
    "aliyun": "阿里云盘",
    "uc": "UC网盘",
    "baidu": "百度网盘",
    "xunlei": "迅雷云盘",
    "123pan": "123云盘",
    "tianyi": "天翼云盘",
    "mobile": "移动云盘",
    "115": "115网盘",
    "pikpak": "PikPak",
}

DRIVE_HOSTS = {
    "quark": ("pan.quark.cn",),
    "aliyun": ("alipan.com", "aliyundrive.com"),
    "uc": ("drive.uc.cn", "pan.uc.cn"),
    "baidu": ("pan.baidu.com",),
    "xunlei": ("pan.xunlei.com",),
    "123pan": ("123pan.com", "123684.com", "123865.com"),
    "tianyi": ("cloud.189.cn",),
    "mobile": ("yun.139.com",),
    "115": ("115.com",),
    "pikpak": ("mypikpak.com",),
}

NON_VIDEO_PATTERN = re.compile(
    r"\.(?:epub|txt|pdf|mobi|azw3|zip|rar|7z|exe|apk|iso)(?:$|[\s\[（(])"
    r"|有声小说|有声剧|电子书",
    re.I,
)


class UpstreamError(RuntimeError):
    pass


class InvalidShareError(UpstreamError):
    pass


class LinkHealth:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.invalid = {}
        self.valid = {}
        self.pending = set()
        self.queue = None
        self.workers_started = False
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                payload = json.load(handle)
            now = time.time()
            for key, expires_at in (payload.get("invalid") or {}).items():
                if isinstance(expires_at, (int, float)) and expires_at > now:
                    self.invalid[str(key)] = float(expires_at)
        except (FileNotFoundError, ValueError, OSError):
            pass

    @staticmethod
    def key(link_id, drive, passcode, source="sopan"):
        prefix = "" if source == "sopan" else source + ":"
        return f"{prefix}{link_id}:{drive}:{passcode}"

    def is_invalid(self, link_id, drive, passcode, source="sopan"):
        key = self.key(link_id, drive, passcode, source)
        with self.lock:
            expires_at = self.invalid.get(key)
            if not expires_at:
                return False
            if expires_at <= time.time():
                self.invalid.pop(key, None)
                return False
            return True

    def needs_check(self, encoded_id):
        try:
            link_id, drive, passcode, _, source = decode_vod_record(encoded_id)
        except ValueError:
            return False
        if source != "sopan":
            return False
        key = self.key(link_id, drive, passcode, source)
        with self.lock:
            if key in self.pending or key in self.invalid:
                return False
            valid_until = self.valid.get(key)
            if valid_until and valid_until > time.monotonic():
                return False
            self.valid.pop(key, None)
            self.pending.add(key)
            return True

    def mark_invalid(self, link_id, drive, passcode, reason, source="sopan"):
        key = self.key(link_id, drive, passcode, source)
        with self.lock:
            self.invalid[key] = time.time() + INVALID_TTL_SECONDS
            self.valid.pop(key, None)
            self.pending.discard(key)
            invalid = dict(self.invalid)
        try:
            common.atomic_write(self.path, json.dumps({"invalid": invalid}, ensure_ascii=False, indent=2))
            print(f"[pan] marked invalid link_id={link_id} drive={drive} reason={reason[:40]}", flush=True)
        except OSError as exc:
            print(f"[pan] cannot persist link health: {type(exc).__name__}", flush=True)

    def mark_valid(self, link_id, drive, passcode, source="sopan"):
        key = self.key(link_id, drive, passcode, source)
        with self.lock:
            self.valid[key] = time.monotonic() + VALID_CHECK_TTL_SECONDS
            was_invalid = key in self.invalid
            self.invalid.pop(key, None)
            self.pending.discard(key)
            invalid = dict(self.invalid)
        if was_invalid:
            try:
                common.atomic_write(self.path, json.dumps({"invalid": invalid}, ensure_ascii=False, indent=2))
            except OSError:
                pass

    def finish_unknown(self, encoded_id):
        try:
            link_id, drive, passcode, _ = decode_vod_id(encoded_id)
        except ValueError:
            return
        with self.lock:
            self.pending.discard(self.key(link_id, drive, passcode))

    def start_workers(self):
        with self.lock:
            if self.workers_started:
                return
            self.workers_started = True
            import queue
            self.queue = queue.Queue(maxsize=120)
        for _ in range(3):
            thread = threading.Thread(target=self._worker, daemon=True, name="pan-health")
            thread.start()

    def schedule(self, encoded_ids):
        self.start_workers()
        for encoded_id in encoded_ids:
            if not self.needs_check(encoded_id):
                continue
            try:
                self.queue.put_nowait(encoded_id)
            except Exception:
                self.finish_unknown(encoded_id)
                break

    def _worker(self):
        while True:
            encoded_id = self.queue.get()
            try:
                link_id, drive, passcode, _ = decode_vod_id(encoded_id)
                resolve_share(link_id, drive, passcode)
            except InvalidShareError:
                pass
            except Exception:
                self.finish_unknown(encoded_id)
            finally:
                self.queue.task_done()


link_health = LinkHealth(HEALTH_PATH)


class TTLCache:
    def __init__(self, max_entries=800):
        self.max_entries = max_entries
        self.values = {}
        self.lock = threading.Lock()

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
                now = time.monotonic()
                expired = [key for key, entry in self.values.items() if entry[0] <= now]
                for old_key in expired:
                    self.values.pop(old_key, None)
            if len(self.values) >= self.max_entries:
                oldest = next(iter(self.values))
                self.values.pop(oldest, None)
            self.values[key] = (time.monotonic() + ttl, value)


search_cache = TTLCache()
resolve_cache = TTLCache()
resolve_locks = {}
resolve_locks_guard = threading.Lock()


def normalize_title(value: str) -> str:
    return re.sub(r"[\W_]+", "", str(value or "").lower(), flags=re.UNICODE)


def title_matches(keyword: str, title: str) -> bool:
    normalized_keyword = normalize_title(keyword)
    normalized_title = normalize_title(title)
    if not normalized_keyword or not normalized_title:
        return False
    if normalized_keyword in normalized_title:
        return True
    tokens = [normalize_title(token) for token in str(keyword).split()]
    tokens = [token for token in tokens if len(token) >= 2]
    return bool(tokens) and all(token in normalized_title for token in tokens)


def encode_vod_id(
    link_id: int, drive: str, passcode: str, title: str, source: str = "sopan"
) -> str:
    values = [link_id, drive, passcode or "", title]
    if source != "sopan":
        values.append(source)
    raw = json.dumps(values, ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_vod_record(vod_id: str):
    try:
        padding = "=" * (-len(vod_id) % 4)
        raw = base64.urlsafe_b64decode(vod_id + padding)
        values = json.loads(raw.decode("utf-8"))
        if not isinstance(values, list) or len(values) not in (4, 5):
            raise ValueError
        link_id, drive, passcode, title = values[:4]
        source = values[4] if len(values) == 5 else "sopan"
        if not isinstance(link_id, int) or drive not in DRIVE_HOSTS:
            raise ValueError
        if source not in ("sopan", "wogg"):
            raise ValueError
        return link_id, str(drive), str(passcode or ""), str(title or ""), source
    except Exception as exc:
        raise ValueError("无效的网盘结果 ID") from exc


def decode_vod_id(vod_id: str):
    return decode_vod_record(vod_id)[:4]


def drive_label(drive: str) -> str:
    return DRIVE_LABELS.get(drive, drive)


def icon_url(base_url: str) -> str:
    return base_url.rstrip("/") + "/pan-icon.png"


def search(keyword: str, page: int, base_url: str, drive_filter: str = ""):
    keyword = keyword.strip()
    if not keyword:
        return {"page": 1, "pagecount": 0, "limit": 20, "total": 0, "list": []}

    if drive_filter and drive_filter not in DRIVE_HOSTS:
        raise ValueError("不支持的网盘类型")
    cache_key = (keyword, page, drive_filter)
    cached = search_cache.get(cache_key)
    if cached is not None:
        payload = cached
    else:
        query = urllib.parse.urlencode({"kw": keyword, "page": page})
        status, body, _ = common.http_get(
            UPSTREAM + "/api/search?" + query,
            timeout=15,
            headers={"X-Sopan-Client": "web", "Accept": "application/json"},
        )
        if status != 200:
            raise UpstreamError(f"网盘搜索上游 HTTP {status}")
        try:
            payload = common.parse_lenient_json(body.decode("utf-8", "replace"))
        except Exception as exc:
            raise UpstreamError("网盘搜索上游返回了无法解析的数据") from exc
        search_cache.set(cache_key, payload, SEARCH_TTL_SECONDS)

    videos = []
    for item in payload.get("items") or []:
        try:
            link_id = int(item.get("link_id"))
        except (TypeError, ValueError):
            continue
        item_drive = str(item.get("drive_type") or "")
        title = str(item.get("title") or "").strip()
        passcode = str(item.get("passcode") or "")
        if item_drive not in DRIVE_HOSTS or (drive_filter and item_drive != drive_filter):
            continue
        if item.get("link_valid") is False:
            continue
        if link_health.is_invalid(link_id, item_drive, passcode):
            continue
        if not title_matches(keyword, title) or NON_VIDEO_PATTERN.search(title):
            continue
        updated = str(item.get("datetime") or "")[:10]
        videos.append(
            {
                "vod_id": encode_vod_id(link_id, item_drive, passcode, title),
                "vod_name": title,
                "vod_remarks": " · ".join(part for part in (drive_label(item_drive), updated) if part),
                "type_name": "网盘",
            }
        )

    poster_matcher.apply_posters(videos, keyword, icon_url(base_url))

    return {
        "page": int(payload.get("page") or page),
        "pagecount": int(payload.get("total_pages") or 0),
        "limit": int(payload.get("page_size") or 20),
        "total": int(payload.get("total") or len(videos)),
        "list": videos,
    }


def search_wogg(keyword: str, page: int, base_url: str, drive_filter: str = ""):
    keyword = keyword.strip()
    if not keyword:
        return {"page": 1, "pagecount": 0, "limit": 20, "total": 0, "list": []}
    if drive_filter and drive_filter != "quark":
        return {"page": page, "pagecount": 0, "limit": 20, "total": 0, "list": []}

    payload = wogg_adapter.search(keyword, page)
    videos = []
    for item in payload.get("items") or []:
        title = item["title"]
        if not title_matches(keyword, title) or NON_VIDEO_PATTERN.search(title):
            continue
        if link_health.is_invalid(item["detail_id"], "quark", "", source="wogg"):
            continue
        remarks = " · ".join(
            part for part in ("玩偶哥哥", item.get("year"), item.get("status")) if part
        )
        videos.append(
            {
                "vod_id": encode_vod_id(
                    item["detail_id"], "quark", "", title, source="wogg"
                ),
                "vod_name": title,
                "vod_pic": item.get("poster") or icon_url(base_url),
                "vod_remarks": remarks,
                "type_name": "网盘",
            }
        )
    return {
        "page": int(payload.get("page") or page),
        "pagecount": int(payload.get("pagecount") or page),
        "limit": 20,
        "total": len(videos),
        "list": videos,
    }


def validate_share_url(value: str, drive: str) -> str:
    parts = urllib.parse.urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise UpstreamError("网盘上游返回了无效的分享地址")
    hostname = parts.hostname.lower()
    allowed = DRIVE_HOSTS[drive]
    if not any(hostname == domain or hostname.endswith("." + domain) for domain in allowed):
        raise UpstreamError("网盘分享地址与网盘类型不一致")
    return value


def with_passcode(share_url: str, passcode: str) -> str:
    if not passcode:
        return share_url
    parts = urllib.parse.urlsplit(share_url)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    existing = {key.lower() for key, _ in query}
    if not existing.intersection({"pwd", "password", "passcode", "pass_code"}):
        query.append(("pwd", passcode))
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), parts.fragment)
    )


def resolve_share(link_id: int, drive: str, passcode: str) -> str:
    cache_key = (link_id, drive, passcode)
    if link_health.is_invalid(link_id, drive, passcode):
        raise InvalidShareError("该分享已确认失效")
    cached = resolve_cache.get(cache_key)
    if cached:
        link_health.mark_valid(link_id, drive, passcode)
        return cached
    with resolve_locks_guard:
        lock = resolve_locks.setdefault(cache_key, threading.Lock())

    with lock:
        cached = resolve_cache.get(cache_key)
        if cached:
            link_health.mark_valid(link_id, drive, passcode)
            return cached
        print(f"[pan] resolving link_id={link_id} drive={drive}", flush=True)
        headers = {"X-Sopan-Client": "web", "Accept": "application/json"}
        try:
            status, body, _, _ = common.http_request(
                f"{UPSTREAM}/api/access/{link_id}",
                method="POST",
                data=b"",
                headers=headers,
                timeout=20,
            )
        except Exception as exc:
            raise UpstreamError(f"网盘检测请求超时或中断：{type(exc).__name__}") from exc
        response_text = body.decode("utf-8", "replace")
        if status != 200:
            detail = ""
            try:
                detail = str(common.parse_lenient_json(response_text).get("detail") or "")[:120]
            except Exception:
                pass
            print(f"[pan] access failed link_id={link_id} HTTP {status} {detail}", flush=True)
            invalid_pattern = r"链接无效|链接已失效|分享(?:已)?(?:失效|不存在|取消|删除)|提取码(?:错误|不正确)"
            if status == 400 and re.search(invalid_pattern, detail, re.I):
                link_health.mark_invalid(link_id, drive, passcode, detail)
                raise InvalidShareError(f"网盘分享已失效：{detail or '链接无效'}")
            raise UpstreamError(f"网盘链接获取失败（HTTP {status}）{detail}")
        try:
            access = common.parse_lenient_json(response_text)
        except Exception as exc:
            raise UpstreamError("网盘检测接口返回异常") from exc
        if access.get("mode") != "direct":
            raise UpstreamError("该链接需要上游转存，当前适配器暂不支持，请换一个结果")

        open_url = access.get("open_url") or access.get("url")
        if not open_url:
            raise UpstreamError("网盘上游未返回打开地址")
        open_url = urllib.parse.urljoin(UPSTREAM + "/", str(open_url))

        try:
            share_url = validate_share_url(open_url, drive)
        except UpstreamError:
            try:
                status, body, _, response_headers = common.http_request(
                    open_url,
                    headers=headers,
                    timeout=20,
                    allow_redirects=False,
                )
            except Exception as exc:
                raise UpstreamError(f"网盘分享跳转超时或中断：{type(exc).__name__}") from exc
            location = response_headers.get("Location", "") if response_headers else ""
            if 300 <= status < 400 and location:
                share_url = urllib.parse.urljoin(open_url, location)
            elif status == 200:
                payload = common.parse_lenient_json(body.decode("utf-8", "replace"))
                share_url = payload.get("open_url") or payload.get("url") or ""
            else:
                print(f"[pan] open failed link_id={link_id} HTTP {status}", flush=True)
                raise UpstreamError(f"网盘分享跳转失败（HTTP {status}）")

        share_url = with_passcode(validate_share_url(str(share_url), drive), passcode)
        resolve_cache.set(cache_key, share_url, RESOLVE_TTL_SECONDS)
        link_health.mark_valid(link_id, drive, passcode)
        print(f"[pan] resolved link_id={link_id}", flush=True)
        return share_url


def detail(vod_ids: str, base_url: str):
    videos = []
    for encoded_id in [value for value in vod_ids.split(",") if value]:
        resolved = resolve_by_id(encoded_id)
        drive = resolved["drive"]
        title = resolved["title"]
        share_url = resolved["url"]
        label = drive_label(drive)
        videos.append(
            {
                "vod_id": encoded_id,
                "vod_name": title or label + "分享",
                "vod_pic": icon_url(base_url),
                "vod_remarks": label,
                "vod_content": "网盘分享结果。播放前需在 TV 端登录对应网盘；无法播放时请返回换一个结果。",
                "vod_play_from": label,
                "vod_play_url": "打开网盘$push://" + share_url,
            }
        )
    return {"code": 1, "list": videos}


def resolve_by_id(encoded_id: str, auto_fallback: bool = False, base_url: str = ""):
    link_id, drive, passcode, title, source = decode_vod_record(encoded_id)
    selected_id = encoded_id
    try:
        if source == "wogg":
            if link_health.is_invalid(link_id, drive, passcode, source="wogg"):
                raise InvalidShareError("该玩偶哥哥详情页已确认没有可用夸克分享")
            try:
                link = wogg_adapter.resolve_share(link_id)
                share_url = with_passcode(
                    validate_share_url(link["url"], drive),
                    str(link.get("passcode") or passcode),
                )
            except wogg_adapter.InvalidShareError as exc:
                link_health.mark_invalid(
                    link_id, drive, passcode, str(exc), source="wogg"
                )
                raise InvalidShareError(str(exc)) from exc
            except wogg_adapter.WoggError as exc:
                raise UpstreamError(str(exc)) from exc
        else:
            share_url = resolve_share(link_id, drive, passcode)
    except InvalidShareError as original_error:
        if not auto_fallback:
            raise
        share_url, selected_id, selected_title = resolve_alternative(
            link_id, drive, title, base_url
        )
        title = selected_title
    return {
        "url": share_url,
        "drive": drive,
        "title": title,
        "id": selected_id,
    }


def resolve_alternative(original_link_id: int, drive: str, title: str, base_url: str):
    if not title.strip():
        raise InvalidShareError("原分享已失效，请返回换一个结果")
    try:
        payload = search(title, 1, base_url or "http://127.0.0.1:8931", drive)
    except (UpstreamError, ValueError) as exc:
        raise InvalidShareError("原分享已失效，且暂时无法获取同类备选，请稍后重试") from exc

    attempted = 0
    for item in payload.get("list", []):
        candidate_id = item.get("vod_id", "")
        try:
            candidate_link_id, candidate_drive, candidate_passcode, candidate_title = decode_vod_id(candidate_id)
        except ValueError:
            continue
        if candidate_drive != drive or candidate_link_id == original_link_id:
            continue
        attempted += 1
        if attempted > 6:
            break
        try:
            share_url = resolve_share(candidate_link_id, candidate_drive, candidate_passcode)
            print(f"[pan] fallback resolved original={original_link_id} candidate={candidate_link_id}", flush=True)
            return share_url, candidate_id, candidate_title
        except InvalidShareError:
            continue
    raise InvalidShareError(f"已自动检查 {attempted} 个同类分享，暂未找到可用链接，请返回换一个结果")
