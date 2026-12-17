# -*- coding: utf-8 -*-
"""Fixed routes for the HuangTao short-drama Spider."""

import urllib.parse

from hub51 import Rejected, _number, _video_id


PREFIX = "/huangtao"
UPSTREAM = "https://a0de7.sezbfidww.cc"
IMAGE_HOSTS = {
    "pic.hfdqcn.cn",
    "new.hfdqcn.cn",
    "image.hfdqcn.cn",
    "pic.aluxvl.cn",
    "aihuangdou.com",
}
CATEGORIES = {"ai-duanju", "ai-manju", "ai-mogai", "ai-meinv"}


def is_playback(path):
    parts = [part for part in path[len(PREFIX):].split("/") if part]
    return len(parts) == 4 and parts[:2] == ["api", "videos"] and parts[3] == "play"


def build_upstream(path, query_string="", upstream=UPSTREAM):
    if not path.startswith(PREFIX):
        raise Rejected("invalid prefix")
    remainder = path[len(PREFIX):]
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
        referer = upstream + upstream_path
        content_type = "text/html; charset=utf-8"
    elif is_playback(path):
        video_id = _video_id(parts[2])
        if set(query) != {"ep"} or len(query["ep"]) != 1:
            raise Rejected("invalid play query")
        episode = _number(query["ep"][0], maximum=500)
        upstream_path = "/api/videos/%s/episodes/%s/playback" % (video_id, episode)
        referer = upstream + "/video/%s/" % video_id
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
        upstream_path = "/search/video/%s/%s" % (encoded, page + "/" if page else "")
        content_type = "text/html; charset=utf-8"
    else:
        raise Rejected("unsupported route")

    return upstream + upstream_path, referer, content_type
