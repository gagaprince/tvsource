# -*- coding: utf-8 -*-

import datetime as dt
import re


HARD_DENY_PATTERNS = [
    r"未成年|幼女|儿童|萝莉|正太|学生|校园|童颜|少女",
    r"强奸|乱伦|侵犯|凌辱|欺辱|暴力|血腥",
    r"偷拍|偷窥|自拍|私拍|探花|嫖娼|卖淫|约炮",
    r"人兽|兽交",
    r"换脸",
    r"网曝|网暴|黑料|门事件|流出|不雅",
    r"福利姬",
]

_DENY_RE = re.compile("|".join(HARD_DENY_PATTERNS), re.I)
MAX_REVIEW_AGE_DAYS = 90


def category_denial_reason(name):
    match = _DENY_RE.search(name or "")
    if not match:
        return ""
    return "命中强制排除词：%s" % match.group(0)


def review_is_current(site_policy, today=None):
    reviewed_at = site_policy.get("reviewed_at")
    if not reviewed_at:
        return False
    try:
        reviewed_date = dt.date.fromisoformat(str(reviewed_at)[:10])
    except ValueError:
        return False
    current = today or dt.date.today()
    return 0 <= (current - reviewed_date).days <= MAX_REVIEW_AGE_DAYS


def validate_site_policy(key, site_policy):
    access_mode = site_policy.get("access_mode")
    if access_mode not in ("browse_locked", "search_verified"):
        raise ValueError("%s: invalid access_mode" % key)
    categories = site_policy.get("categories")
    if not isinstance(categories, dict) or not categories:
        raise ValueError("%s: no allowed categories" % key)
    for category_id, name in categories.items():
        if not str(category_id).strip() or not str(name).strip():
            raise ValueError("%s: empty category id or name" % key)
        reason = category_denial_reason(str(name))
        if reason:
            raise ValueError("%s category %s: %s" % (key, category_id, reason))


def load_policy(path):
    import json
    with open(path, encoding="utf-8") as handle:
        document = json.load(handle)
    if document.get("version") != 1:
        raise ValueError("unsupported category policy version")
    sites = document.get("sites") or {}
    for key, site_policy in sites.items():
        validate_site_policy(key, site_policy)
    return document
