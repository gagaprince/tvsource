# -*- coding: utf-8 -*-
"""Fixed routes for the 91CRD short-drama Spider."""

import urllib.parse

from hub51 import Rejected, _number, _video_id


PREFIX = "/crd91"
UPSTREAM = "https://thu.elqpbtlo.cc"
IMAGE_HOSTS = {"pic.hfdqcn.cn"}
CATEGORIES = {"duanju", "manju", "zhenrenju", "shipin"}


def is_playback(path):
    if not path.startswith(PREFIX):
        return False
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
        if page:
            upstream_path = "/%s/page/%s/" % (category, page)
        else:
            upstream_path = "/%s/" % category
        content_type = "text/html; charset=utf-8"
    elif len(parts) == 3 and parts[0] == "video" and parts[1] in CATEGORIES:
        category = parts[1]
        video_id = _video_id(parts[2])
        if query:
            raise Rejected("unexpected query")
        upstream_path = "/%s/%s/1/" % (category, video_id)
        referer = upstream + upstream_path
        content_type = "text/html; charset=utf-8"
    elif is_playback(path):
        video_id = _video_id(parts[2])
        if set(query) != {"ep"} or len(query["ep"]) != 1:
            raise Rejected("invalid play query")
        episode = _number(query["ep"][0], maximum=500)
        upstream_path = "/api/videos/%s/episodes/%s/playback" % (video_id, episode)
        referer = upstream + "/"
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
        if page:
            upstream_path = "/search/%s/page/%s/" % (encoded, page)
        else:
            upstream_path = "/search/%s/" % encoded
        content_type = "text/html; charset=utf-8"
    else:
        raise Rejected("unsupported route")

    return upstream + upstream_path, referer, content_type
