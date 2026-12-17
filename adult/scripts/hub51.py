# -*- coding: utf-8 -*-
"""Fixed-route local transport for the standalone 51TV Spider."""

import gzip
import http.client
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

UPSTREAM = "https://51djweb.com"
IMAGE_HOSTS = {"pic.utukdp.cn", "pic.tukqxb.cn"}
IMAGE_KEY = b"f5d965df75336270"
IMAGE_IV = b"97b60394abc2fbe1"
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)
CATEGORIES = {"ai-duanju", "51-yuanchuang", "ai-manju", "ai-mogai"}
MAX_BYTES = 8 * 1024 * 1024


class Rejected(ValueError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _number(value, maximum=100):
    if not re.fullmatch(r"[1-9][0-9]{0,2}", value or ""):
        raise Rejected("invalid page")
    number = int(value)
    if number > maximum:
        raise Rejected("number out of range")
    return str(number)


def _video_id(value):
    if not re.fullmatch(r"[0-9]{1,10}", value or "") or int(value) <= 0:
        raise Rejected("invalid video id")
    return value


def build_upstream(path, query_string="", upstream=UPSTREAM):
    if not path.startswith("/hub51"):
        raise Rejected("invalid prefix")
    remainder = path[len("/hub51"):]
    if not remainder.startswith("/"):
        raise Rejected("invalid prefix")
    parts = [part for part in remainder.split("/") if part]
    query = urllib.parse.parse_qs(query_string, keep_blank_values=True)
    upstream = upstream.rstrip("/")
    referer = upstream + "/"

    if len(parts) in (1, 2) and parts[0] in CATEGORIES:
        category = parts[0]
        page = ""
        if len(parts) == 2:
            page = _number(parts[1])
            if page == "1":
                page = ""
        if query:
            raise Rejected("unexpected query")
        upstream_path = "/%s/%s" % (category, page + "/" if page else "")
        content_type = "text/html; charset=utf-8"
    elif len(parts) == 2 and parts[0] == "video":
        video_id = _video_id(parts[1])
        if query:
            raise Rejected("unexpected query")
        upstream_path = "/video/%s/" % video_id
        referer = UPSTREAM + upstream_path
        content_type = "text/html; charset=utf-8"
    elif len(parts) == 4 and parts[:2] == ["api", "videos"] and parts[3] == "play":
        video_id = _video_id(parts[2])
        allowed = {"ep", "page_texts"}
        if set(query) - allowed or "ep" not in query or len(query["ep"]) != 1:
            raise Rejected("invalid play query")
        episode = _number(query["ep"][0], maximum=500)
        page_texts = query.get("page_texts", ["0"])[0]
        if page_texts != "0" or len(query.get("page_texts", ["0"])) != 1:
            raise Rejected("invalid page_texts")
        upstream_path = "/api/videos/%s/play?%s" % (
            video_id,
            urllib.parse.urlencode({"ep": episode, "page_texts": "0"}),
        )
        referer = UPSTREAM + "/video/%s/" % video_id
        content_type = "application/json; charset=utf-8"
    elif len(parts) in (3, 4) and parts[:2] == ["search", "video"]:
        keyword = urllib.parse.unquote(parts[2])
        if (
            not keyword
            or keyword in (".", "..")
            or "/" in keyword
            or "\\" in keyword
            or len(keyword) > 80
            or any(ord(char) < 32 for char in keyword)
        ):
            raise Rejected("invalid keyword")
        page = ""
        if len(parts) == 4:
            page = _number(parts[3])
            if page == "1":
                page = ""
        if query:
            raise Rejected("unexpected query")
        encoded = urllib.parse.quote(keyword, safe="")
        upstream_path = "/search/video/%s/%s" % (
            encoded, page + "/" if page else ""
        )
        content_type = "text/html; charset=utf-8"
    else:
        raise Rejected("unsupported route")

    return upstream + upstream_path, referer, content_type


def build_image_upstream(query_string="", upstream=UPSTREAM, image_hosts=IMAGE_HOSTS):
    query = urllib.parse.parse_qs(query_string, keep_blank_values=True)
    if set(query) != {"url"} or len(query["url"]) != 1:
        raise Rejected("invalid image query")
    value = query["url"][0]
    if len(value) > 4096:
        raise Rejected("image URL too long")
    parts = urllib.parse.urlsplit(value)
    try:
        port = parts.port
    except ValueError as exc:
        raise Rejected("invalid image port") from exc
    if (
        parts.scheme != "https"
        or parts.hostname not in image_hosts
        or port not in (None, 443)
        or parts.username
        or parts.password
    ):
        raise Rejected("image host is not allowed")
    return value, upstream.rstrip("/") + "/", "image/*"


def image_content_type(body):
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(body) >= 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    raise Rejected("upstream response is not a supported image")


def decode_image(body):
    try:
        image_content_type(body)
        return body
    except Rejected:
        pass
    if not body or len(body) % 16:
        raise Rejected("invalid encrypted image length")
    try:
        result = subprocess.run(
            [
                "openssl", "enc", "-d", "-aes-128-cbc", "-nosalt", "-nopad",
                "-K", IMAGE_KEY.hex(), "-iv", IMAGE_IV.hex(),
            ],
            input=body,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Rejected("image decryptor unavailable") from exc
    if result.returncode != 0:
        raise Rejected("image decryption failed")
    image_content_type(result.stdout)
    return result.stdout


def fetch(url, referer, proxy=None, allow_redirects=True, method="GET", data=None):
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "identity",
        "Referer": referer,
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    handlers = []
    if not allow_redirects:
        handlers.append(_NoRedirect())
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    last_error = None
    for attempt in range(3):
        try:
            response = opener.open(request, timeout=30)
            status = response.status
            body = response.read(MAX_BYTES)
            encoding = response.headers.get("Content-Encoding", "")
            response.close()
            break
        except urllib.error.HTTPError as exc:
            status = exc.code
            body = exc.read(MAX_BYTES)
            encoding = exc.headers.get("Content-Encoding", "") if exc.headers else ""
            exc.close()
            if status < 500 or attempt == 2:
                break
            last_error = None
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError) as exc:
            last_error = exc
            if attempt == 2:
                raise
        time.sleep(0.4 * (attempt + 1))
    else:
        if last_error:
            raise last_error
        raise RuntimeError("upstream request failed")
    if "gzip" in encoding.lower():
        body = gzip.decompress(body)
    return status, body


def proxy_from_environment():
    return (
        os.environ.get("TVSOURCE_HUB51_PROXY", "").strip()
        or os.environ.get("HTTPS_PROXY", "").strip()
        or os.environ.get("https_proxy", "").strip()
    )
