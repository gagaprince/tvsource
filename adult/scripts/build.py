# -*- coding: utf-8 -*-
"""Build a minimal TVBox config from reviewed adult category policies."""

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import policy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CANDIDATES = os.path.join(ROOT, "sources", "vod_candidates.json")
DEFAULT_STATUS = os.path.join(ROOT, "sources", "vod_status.json")
DEFAULT_POLICY = os.path.join(ROOT, "sources", "category_policy.json")
DEFAULT_CUSTOM_SITES = os.path.join(ROOT, "sources", "custom_sites.json")
DEFAULT_OUTPUT_DIR = os.path.join(ROOT, "output")
MAX_SITES = 20
MIN_SCORE = 60.0
ALIYUN_RANK = {"reachable": 2, "unknown": 1, "unreachable": 0}
CUSTOM_APIS = {
    "a18_51hub": "csp_TvSource51Hub",
    "a18_huangtao": "csp_TvSourceHuangTao",
    "a18_91crdjai": "csp_TvSource91Crd",
    "a18_beer": "csp_TvSourceBeer",
}
CUSTOM_RELAY_PATHS = {
    "a18_51hub": "hub51",
    "a18_huangtao": "huangtao",
    "a18_91crdjai": "crd91",
    "a18_beer": "beer",
}
CUSTOM_SEARCH_OFF = {"a18_beer"}


def validate_candidate(item):
    key = item.get("key", "")
    if not key.startswith("a18_"):
        raise ValueError("%s: adult site key must start with a18_" % key)
    if item.get("type") not in (0, 1):
        raise ValueError("%s: type must be 0 or 1" % key)
    parts = urllib.parse.urlsplit(item.get("api", ""))
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("%s: HTTPS API is required" % key)
    if parts.username or parts.password:
        raise ValueError("%s: credentials in API are not allowed" % key)
    if not item.get("name"):
        raise ValueError("%s: missing display name" % key)
    if item.get("aliyun_access", "unknown") not in ALIYUN_RANK:
        raise ValueError("%s: invalid aliyun_access" % key)


def aliyun_rank(item):
    return ALIYUN_RANK[item.get("aliyun_access", "unknown")]


def audit_is_current(audit):
    if not audit.get("complete"):
        return False
    audited_at = audit.get("audited_at")
    if not audited_at:
        return False
    try:
        audited_date = dt.date.fromisoformat(str(audited_at)[:10])
    except ValueError:
        return False
    age = (dt.date.today() - audited_date).days
    return 0 <= age <= policy.MAX_REVIEW_AGE_DAYS


def evaluate_site(item, state, site_policy, local_preview):
    key = item["key"]
    if not state:
        return None, "missing probe status"
    if not state.get("alive") or state.get("fail_streak"):
        return None, "not alive"
    if float(state.get("score") or 0) < MIN_SCORE:
        return None, "score below %s" % MIN_SCORE
    if site_policy.get("access_mode") == "search_verified":
        if not state.get("search_ok"):
            return None, "search not verified"
    elif site_policy.get("access_mode") != "browse_locked":
        return None, "invalid access mode"

    if local_preview:
        if site_policy.get("review_status") not in ("local_preview", "reviewed"):
            return None, "not approved for local preview"
    else:
        if site_policy.get("review_status") != "reviewed":
            return None, "not manually reviewed for production"
        if not policy.review_is_current(site_policy):
            return None, "manual review missing or older than 90 days"

    audit = state.get("category_audit") or {}
    if not audit_is_current(audit):
        return None, "category audit incomplete or stale"
    if audit.get("category_signature") != state.get("category_signature"):
        return None, "category signature differs from probe"

    expected = site_policy["categories"]
    checks = {str(entry.get("id")): entry for entry in audit.get("categories") or []}
    if set(checks) != {str(category_id) for category_id in expected}:
        return None, "audited category set differs from policy"
    names = []
    for category_id, expected_name in expected.items():
        check = checks.get(str(category_id)) or {}
        if not check.get("ok") or check.get("name") != expected_name:
            return None, "category %s failed audit" % category_id
        reason = policy.category_denial_reason(expected_name)
        if reason:
            return None, reason
        names.append(expected_name)
    if not names:
        return None, "no allowed categories"

    record = {
        "item": item,
        "state": state,
        "policy": site_policy,
        "categories": names,
        "searchable": 1 if site_policy.get("access_mode") == "search_verified" else 0,
    }
    return record, ""


def select_sites(
    candidates, status_document, policy_document, local_preview=False,
    aliyun_only=False, limit=MAX_SITES
):
    status_sites = status_document.get("sites") or {}
    policy_sites = policy_document.get("sites") or {}
    candidate_keys = set()
    records = []
    rejected = {}
    for item in candidates:
        key = item["key"]
        candidate_keys.add(key)
        if not item.get("enabled", True):
            continue
        validate_candidate(item)
        if aliyun_only and item.get("aliyun_access") != "reachable":
            rejected[key] = "not verified reachable from Aliyun"
            continue
        site_policy = policy_sites.get(key)
        if not site_policy:
            rejected[key] = "missing category policy"
            continue
        record, reason = evaluate_site(
            item, status_sites.get(key), site_policy, local_preview
        )
        if record:
            records.append(record)
        else:
            rejected[key] = reason

    unknown_policy = set(policy_sites) - candidate_keys
    if unknown_policy:
        raise ValueError("policy references unknown/disabled candidates: %s" % ", ".join(
            sorted(unknown_policy)
        ))

    best_by_brand = {}
    for record in records:
        brand = record["item"].get("brand") or record["item"]["key"]
        current = best_by_brand.get(brand)
        if current is None or (
            aliyun_rank(record["item"]), record["state"].get("score", 0),
            record["item"]["key"],
        ) > (
            aliyun_rank(current["item"]), current["state"].get("score", 0),
            current["item"]["key"],
        ):
            best_by_brand[brand] = record
    picked = sorted(
        best_by_brand.values(),
        key=lambda record: (
            -aliyun_rank(record["item"]),
            -float(record["state"].get("score") or 0),
            record["item"]["key"],
        ),
    )[:max(0, limit)]
    return picked, rejected


def select_custom_sites(document, local_preview=False):
    if document.get("version") != 1:
        raise ValueError("unsupported custom sites version")
    records = []
    for item in document.get("sites") or []:
        if not item.get("enabled", True):
            continue
        key = item.get("key", "")
        if key not in CUSTOM_APIS or item.get("api") != CUSTOM_APIS[key]:
            raise ValueError("custom site is not allowlisted: %s" % key)
        if item.get("type") != 3:
            raise ValueError("%s: custom site must use type 3" % key)
        if not re.fullmatch(
            r"jar/tvsource-(?:51hub|custom)-v[0-9]+\.jar", item.get("jar_path", "")
        ):
            raise ValueError("%s: invalid versioned jar path" % key)
        expected_relay = CUSTOM_RELAY_PATHS.get(key)
        if not expected_relay or item.get("relay_path", expected_relay) != expected_relay:
            raise ValueError("%s: invalid custom relay path" % key)
        image_hosts = item.get("image_hosts", [])
        if not isinstance(image_hosts, list) or any(
            not isinstance(host, str) or not host or "/" in host
            for host in image_hosts
        ):
            raise ValueError("%s: invalid image host allowlist" % key)
        site_parts = urllib.parse.urlsplit(item.get("site", ""))
        if site_parts.scheme != "https" or not site_parts.hostname:
            raise ValueError("%s: HTTPS site origin is required" % key)
        categories = item.get("categories")
        if not isinstance(categories, list) or not categories:
            raise ValueError("%s: missing custom categories" % key)
        for name in categories:
            reason = policy.category_denial_reason(name)
            if reason:
                raise ValueError("%s category %s: %s" % (key, name, reason))
        if item.get("searchable") not in (0, 1):
            raise ValueError("%s: searchable must be 0 or 1" % key)
        if key in CUSTOM_SEARCH_OFF and item.get("searchable") != 0:
            raise ValueError("%s: search must remain disabled for mixed sites" % key)
        if local_preview:
            if item.get("review_status") not in ("local_preview", "reviewed"):
                raise ValueError("%s: not approved for local preview" % key)
        elif item.get("review_status") != "reviewed" or not policy.review_is_current(item):
            raise ValueError("%s: custom site has no current production review" % key)
        records.append({"custom": True, "item": item, "categories": categories})
    return records


def render(
    records, local_preview=False, relay_base_url="", preview_label="本地预览",
    jar_base_url="", hub51_base_url="", custom_relay_origin=""
):
    sites = []
    global_spider = ""
    for record in records:
        item = record["item"]
        name = item["name"]
        if record.get("custom"):
            if not jar_base_url:
                raise ValueError("custom sites require an absolute jar base URL")
            if custom_relay_origin:
                hub_base = custom_relay_origin.rstrip("/") + "/" + item.get(
                    "relay_path", CUSTOM_RELAY_PATHS[item["key"]]
                )
            elif item["key"] in ("a18_huangtao", "a18_beer"):
                raise ValueError(
                    "%s requires --custom-relay-origin or --relay-base-url" % item["key"]
                )
            else:
                hub_base = hub51_base_url or item["site"]
            site = {
                "key": item["key"],
                "name": name,
                "type": 3,
                "api": item["api"],
                "jar": jar_base_url.rstrip("/") + "/" + item["jar_path"],
                "ext": json.dumps({"site": item["site"], "base": hub_base},
                                  ensure_ascii=False, separators=(",", ":")),
                "searchable": item["searchable"],
                "quickSearch": item["searchable"],
                "filterable": 0,
                "timeout": int(item.get("timeout", 30)),
                "categories": record["categories"],
            }
            if global_spider and global_spider != site["jar"]:
                raise ValueError("custom sites must share one preload jar")
            global_spider = site["jar"]
            if relay_base_url or hub51_base_url or custom_relay_origin:
                options = json.loads(site["ext"])
                options["imageProxy"] = True
                site["ext"] = json.dumps(
                    options, ensure_ascii=False, separators=(",", ":")
                )
            if local_preview:
                site["name"] = "[%s] %s" % (preview_label, name)
            sites.append(site)
            continue
        api = item["api"]
        if local_preview:
            name = "[%s] %s" % (preview_label, name)
        if relay_base_url:
            api = relay_base_url.rstrip("/") + "/cms/" + item["key"]
        sites.append({
            "key": item["key"],
            "name": name,
            "type": item["type"],
            "api": api,
            "searchable": record["searchable"],
            "quickSearch": record["searchable"],
            "filterable": 0,
            "timeout": 15,
            "categories": record["categories"],
        })
    document = {"spider": global_spider, "sites": sites}
    allow_http = local_preview and bool(relay_base_url or jar_base_url or hub51_base_url)
    validate_document(document, allow_http=allow_http)
    return document


def validate_document(document, allow_http=False):
    sites = document.get("sites")
    if not isinstance(sites, list):
        raise ValueError("sites must be a list")
    if len(sites) > MAX_SITES:
        raise ValueError("more than %s sites" % MAX_SITES)
    if document.get("jar"):
        raise ValueError("global jar must be empty")
    global_spider = document.get("spider", "")
    if not isinstance(global_spider, str):
        raise ValueError("global spider must be a string")
    keys = set()
    custom_jars = set()
    for site in sites:
        key = site.get("key", "")
        if not key.startswith("a18_") or key in keys:
            raise ValueError("invalid or duplicate site key: %s" % key)
        keys.add(key)
        is_custom = key in CUSTOM_APIS or site.get("type") == 3
        if is_custom:
            if key not in CUSTOM_APIS or site.get("type") != 3:
                raise ValueError("custom site is not allowlisted: %s" % key)
            if site.get("api") != CUSTOM_APIS[key]:
                raise ValueError("invalid custom spider API for %s" % key)
            jar = site.get("jar", "")
            jar_parts = urllib.parse.urlsplit(jar)
            if jar_parts.scheme == "http" and not allow_http:
                raise ValueError("HTTPS jar required for %s" % key)
            if jar_parts.scheme not in ("http", "https") or not jar_parts.hostname:
                raise ValueError("invalid jar URL for %s" % key)
            custom_jars.add(jar)
            if jar_parts.username or jar_parts.password:
                raise ValueError("credentials in jar URL are not allowed")
            try:
                options = json.loads(site.get("ext", ""))
            except (TypeError, ValueError) as exc:
                raise ValueError("invalid ext JSON for %s" % key) from exc
            if set(options) - {"site", "base", "imageProxy"}:
                raise ValueError("unsupported ext options for %s" % key)
            for option_name in ("site", "base"):
                option_parts = urllib.parse.urlsplit(options.get(option_name, ""))
                if option_parts.scheme == "http" and not allow_http:
                    raise ValueError("HTTPS %s required for %s" % (option_name, key))
                if option_parts.scheme not in ("http", "https") or not option_parts.hostname:
                    raise ValueError("invalid %s URL for %s" % (option_name, key))
            if "imageProxy" in options and not isinstance(options["imageProxy"], bool):
                raise ValueError("imageProxy must be a boolean for %s" % key)
        else:
            if site.get("jar") or site.get("ext"):
                raise ValueError("adult CMS sites must not use jar/ext")
            parts = urllib.parse.urlsplit(site.get("api", ""))
            if parts.scheme == "http" and not allow_http:
                raise ValueError("HTTPS API required outside local relay preview: %s" % key)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise ValueError("invalid API URL for %s" % key)
            if parts.username or parts.password:
                raise ValueError("credentials in API URL are not allowed")
        if site.get("searchable") == 0 and site.get("quickSearch") != 0:
            raise ValueError("quickSearch must follow searchable for %s" % key)
        categories = site.get("categories")
        if not isinstance(categories, list) or not categories:
            raise ValueError("missing categories for %s" % key)
        for name in categories:
            reason = policy.category_denial_reason(name)
            if reason:
                raise ValueError("%s category %s: %s" % (key, name, reason))
    if custom_jars:
        if len(custom_jars) != 1 or global_spider not in custom_jars:
            raise ValueError("global spider must preload the sole custom jar")
    elif global_spider:
        raise ValueError("global spider is only allowed for custom sites")
    return True


def main():
    parser = argparse.ArgumentParser(description="Build isolated 18+ TVBox config")
    parser.add_argument("--candidates", default=DEFAULT_CANDIDATES)
    parser.add_argument("--status", default=DEFAULT_STATUS)
    parser.add_argument("--policy", default=DEFAULT_POLICY)
    parser.add_argument("--custom-sites", default=DEFAULT_CUSTOM_SITES)
    parser.add_argument("--output")
    parser.add_argument("--local-preview", action="store_true")
    parser.add_argument("--include-custom", action="store_true")
    parser.add_argument("--custom-only", action="store_true")
    parser.add_argument(
        "--jar-base-url",
        default=os.environ.get("TVSOURCE_JAR_BASE_URL", "").strip(),
    )
    parser.add_argument(
        "--hub51-base-url",
        default=os.environ.get("TVSOURCE_HUB51_BASE_URL", "").strip(),
    )
    parser.add_argument(
        "--custom-relay-origin",
        default=os.environ.get("TVSOURCE_CUSTOM_RELAY_ORIGIN", "").strip(),
        help="Public origin for custom-site relays; each site appends its fixed path",
    )
    parser.add_argument(
        "--aliyun-only",
        action="store_true",
        help="only include candidates verified reachable from the Aliyun VPS",
    )
    parser.add_argument(
        "--relay-base-url",
        default=os.environ.get("TVSOURCE_RELAY_BASE_URL", "").strip(),
        help="Local preview origin, for example http://192.168.1.23:8940",
    )
    parser.add_argument(
        "--preview-label",
        choices=("本地预览", "云端预览"),
        default="本地预览",
        help="Visible label for non-production preview configs",
    )
    args = parser.parse_args()

    policy_document = policy.load_policy(args.policy)
    custom_records = []
    if args.include_custom or args.custom_only:
        custom_document = json.load(open(args.custom_sites, encoding="utf-8"))
        custom_records = select_custom_sites(custom_document, args.local_preview)
        if args.aliyun_only:
            custom_records = [
                record for record in custom_records
                if record["item"].get("aliyun_access") == "reachable"
            ]
        for record in custom_records:
            jar_path = os.path.join(DEFAULT_OUTPUT_DIR, record["item"]["jar_path"])
            if not os.path.isfile(jar_path):
                raise SystemExit("custom Spider jar is missing: %s" % jar_path)

    rejected = {}
    if args.custom_only:
        records = []
    else:
        candidates = json.load(open(args.candidates, encoding="utf-8"))
        status_document = json.load(open(args.status, encoding="utf-8"))
        records, rejected = select_sites(
            candidates, status_document, policy_document, args.local_preview,
            args.aliyun_only, limit=MAX_SITES - len(custom_records)
        )
    if not records and not custom_records:
        details = "; ".join("%s=%s" % item for item in sorted(rejected.items()))
        raise SystemExit("no publishable sites; refusing to overwrite with empty config. " + details)

    output = args.output
    if not output:
        if args.custom_only:
            filename = "config.51hub.local.json"
        else:
            filename = "config.local.json" if args.local_preview else "config.json"
        output = os.path.join(DEFAULT_OUTPUT_DIR, filename)
    if args.local_preview and os.path.basename(output) == "config.json":
        raise SystemExit("local preview must not overwrite production config.json")
    if args.relay_base_url:
        if not args.local_preview:
            raise SystemExit("--relay-base-url is restricted to --local-preview")
        parts = urllib.parse.urlsplit(args.relay_base_url)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path not in ("", "/"):
            raise SystemExit("--relay-base-url must be an origin without a path")
    if args.preview_label != "本地预览" and not args.local_preview:
        raise SystemExit("--preview-label requires --local-preview")

    jar_base_url = args.jar_base_url
    hub51_base_url = args.hub51_base_url
    if args.relay_base_url:
        jar_base_url = jar_base_url or args.relay_base_url
        hub51_base_url = hub51_base_url or args.relay_base_url + "/hub51"
        custom_relay_origin = args.custom_relay_origin or args.relay_base_url
    else:
        custom_relay_origin = args.custom_relay_origin
    if custom_records and not jar_base_url:
        raise SystemExit("custom sites require --jar-base-url or --relay-base-url")
    for option_name, value in (
        ("--jar-base-url", jar_base_url),
        ("--hub51-base-url", hub51_base_url),
        ("--custom-relay-origin", custom_relay_origin),
    ):
        if not value:
            continue
        parts = urllib.parse.urlsplit(value)
        if (
            parts.scheme not in ("http", "https") or not parts.netloc
            or parts.query or parts.fragment
            or parts.username or parts.password
        ):
            raise SystemExit("%s must be an HTTP(S) URL prefix without query" % option_name)

    all_records = records + custom_records
    document = render(
        all_records, args.local_preview, args.relay_base_url, args.preview_label,
        jar_base_url=jar_base_url, hub51_base_url=hub51_base_url,
        custom_relay_origin=custom_relay_origin,
    )
    common.atomic_write(output, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    os.chmod(output, 0o644)
    print("generated %s with %s sites%s" % (
        output, len(all_records), " (local preview)" if args.local_preview else ""
    ))
    for index, record in enumerate(all_records, 1):
        if record.get("custom"):
            item = record["item"]
            print("  %2s custom      %6s %s categories=%s search=%s" % (
                index, "jar", item["name"], len(record["categories"]), item["searchable"]
            ))
            continue
        print("  %2s aliyun=%-11s %5sms %6s %s categories=%s search=%s" % (
            index,
            record["item"].get("aliyun_access", "unknown"),
            record["state"].get("latency_ms"),
            record["state"].get("score"),
            record["item"]["name"],
            len(record["categories"]),
            record["searchable"],
        ))
    for key, reason in sorted(rejected.items()):
        print("  excluded %s: %s" % (key, reason))


if __name__ == "__main__":
    main()
