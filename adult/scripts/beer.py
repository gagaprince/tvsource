# -*- coding: utf-8 -*-
"""Fixed routes for the 51吃瓜 Typecho Spider."""

import re
import urllib.parse

from hub51 import Rejected, _video_id


PREFIX = "/beer"
UPSTREAM = "https://beer.nsgztdfs.cc"
IMAGE_HOSTS = {"pic.ksfwni.cn"}
CATEGORIES = {
    "cbdj", "51djc", "ysyl", "jpdm", "yczq", "snsn", "dcbq", "zzs", "mrds","whhj", "mrdg","qghj","rdsj", "bkdg", "lldd", "thjx", "xsxy", "whhl", "ldcg", "rrcg",
}


def _page(value):
    if not re.fullmatch(r"[1-9][0-9]{0,3}", value or ""):
        raise Rejected("invalid page")
    number = int(value)
    if number > 10000:
        raise Rejected("page out of range")
    return str(number)


def build_upstream(path, query_string="", upstream=UPSTREAM):
    if not path.startswith(PREFIX):
        raise Rejected("invalid prefix")
    remainder = path[len(PREFIX):]
    if not remainder.startswith("/"):
        raise Rejected("invalid prefix")
    parts = [part for part in remainder.split("/") if part]
    query = urllib.parse.parse_qs(query_string, keep_blank_values=True)
    if query:
        raise Rejected("unexpected query")
    upstream = upstream.rstrip("/")
    referer = upstream + "/"

    if len(parts) in (2, 3) and parts[0] == "category" and parts[1] in CATEGORIES:
        category = parts[1]
        page = ""
        if len(parts) == 3:
            page = _page(parts[2])
            if page == "1":
                page = ""
        upstream_path = "/category/%s/%s" % (
            category, page + "/" if page else ""
        )
        content_type = "text/html; charset=utf-8"
    elif len(parts) == 2 and parts[0] == "video":
        video_id = _video_id(parts[1])
        upstream_path = "/archives/%s/" % video_id
        referer = upstream + upstream_path
        content_type = "text/html; charset=utf-8"
    else:
        raise Rejected("unsupported route")

    return upstream + upstream_path, referer, content_type
