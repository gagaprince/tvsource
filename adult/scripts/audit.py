# -*- coding: utf-8 -*-
"""Verify only the explicitly allowed categories for each adult site."""

import argparse
import datetime as dt
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cms
import common
import policy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CANDIDATES = os.path.join(ROOT, "sources", "vod_candidates.json")
DEFAULT_STATUS = os.path.join(ROOT, "sources", "vod_status.json")
DEFAULT_POLICY = os.path.join(ROOT, "sources", "category_policy.json")
DEFAULT_MIN_TOTAL = 20


def audit_category(candidate, category_id, expected_name, min_total):
    result = {
        "id": str(category_id),
        "name": expected_name,
        "item_count": 0,
        "total": 0,
        "play_fields": 0,
        "ok": False,
        "error": "",
    }
    url = cms.detail_url(candidate["api"], candidate["type"], category_id, 1)
    last_error = ""
    for attempt in range(2):
        try:
            status, body, elapsed = common.http_get(url, timeout=15)
            cms.ensure_ok(status, "category %s" % category_id)
            listing = cms.parse_listing(
                candidate["type"], body.decode("utf-8", "replace")
            )
            result.update({
                "item_count": listing["item_count"],
                "total": listing["total"],
                "page_count": listing["page_count"],
                "play_fields": listing["play_fields"],
                "latency_ms": elapsed,
            })
            if listing["item_count"] <= 0:
                raise cms.UpstreamError("first page is empty")
            if listing["total"] < min_total:
                raise cms.UpstreamError(
                    "total %s below minimum %s" % (listing["total"], min_total)
                )
            if listing["play_fields"] <= 0:
                raise cms.UpstreamError("no playable fields on first page")
            result["ok"] = True
            return result
        except Exception as exc:
            last_error = "%s: %s" % (type(exc).__name__, str(exc)[:180])
            if attempt == 0:
                time.sleep(0.5)
    result["error"] = last_error
    return result


def audit_site(candidate, site_policy, min_total):
    result = {
        "audited_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "complete": False,
        "min_total": min_total,
        "category_signature": "",
        "categories": [],
        "error": "",
    }
    try:
        status, body, _ = common.http_get(
            cms.join_api(candidate["api"], "ac=list"), timeout=12
        )
        cms.ensure_ok(status, "ac=list")
        categories = cms.parse_categories(
            candidate["type"], body.decode("utf-8", "replace")
        )
        if not categories:
            raise cms.UpstreamError("empty category list")
        result["category_signature"] = cms.category_signature(categories)
        actual = {item["id"]: item["name"] for item in categories}
        expected = site_policy["categories"]
        mismatches = []
        for category_id, name in expected.items():
            actual_name = actual.get(str(category_id))
            if actual_name != name:
                mismatches.append("%s expected=%s actual=%s" % (
                    category_id, name, actual_name or "missing"
                ))
        if mismatches:
            result["error"] = "; ".join(mismatches[:5])
            return result
    except Exception as exc:
        result["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:180])
        return result

    checks = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {
            pool.submit(audit_category, candidate, category_id, name, min_total): category_id
            for category_id, name in expected.items()
        }
        for future in as_completed(futures):
            checks.append(future.result())
    order = {str(category_id): index for index, category_id in enumerate(expected)}
    checks.sort(key=lambda item: order[item["id"]])
    result["categories"] = checks
    failures = [item for item in checks if not item["ok"]]
    result["complete"] = not failures
    if failures:
        result["error"] = "%s allowed categories failed" % len(failures)
    return result


def run(candidates_path, status_path, policy_path, keys=None, min_total=DEFAULT_MIN_TOTAL):
    candidates = json.load(open(candidates_path, encoding="utf-8"))
    status_document = json.load(open(status_path, encoding="utf-8"))
    policy_document = policy.load_policy(policy_path)
    sites_status = status_document.setdefault("sites", {})
    candidate_map = {item["key"]: item for item in candidates}
    selected = []
    for key, site_policy in policy_document["sites"].items():
        if keys and key not in keys:
            continue
        candidate = candidate_map.get(key)
        if not candidate or not candidate.get("enabled", True):
            continue
        state = sites_status.get(key) or {}
        if not state.get("category_signature"):
            state["category_signature"] = ""
        selected.append((candidate, site_policy, state))

    if not selected:
        raise SystemExit("no matching enabled candidates and policy entries")

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {
            pool.submit(audit_site, candidate, site_policy, min_total): candidate["key"]
            for candidate, site_policy, _ in selected
        }
        for future in as_completed(futures):
            key = futures[future]
            candidate = candidate_map[key]
            try:
                audit = future.result()
            except Exception as exc:
                audit = {
                    "complete": False,
                    "categories": [],
                    "error": "%s: %s" % (type(exc).__name__, str(exc)[:180]),
                }
            state = sites_status.setdefault(key, {})
            previous_signature = state.get("category_signature") or ""
            if (
                audit.get("category_signature")
                and previous_signature
                and audit["category_signature"] != previous_signature
            ):
                audit["complete"] = False
                audit["error"] = "category structure changed since probe"
            state["category_audit"] = audit
            print("%s complete=%s categories=%s %s" % (
                key, audit.get("complete"), len(audit.get("categories") or []),
                audit.get("error", "")[:140],
            ))

    status_document["last_category_audit"] = dt.datetime.now().astimezone().isoformat(
        timespec="seconds"
    )
    common.atomic_write(
        status_path, json.dumps(status_document, ensure_ascii=False, indent=2)
    )
    return status_document


def main():
    parser = argparse.ArgumentParser(description="Audit approved adult CMS categories")
    parser.add_argument("--candidates", default=DEFAULT_CANDIDATES)
    parser.add_argument("--status", default=DEFAULT_STATUS)
    parser.add_argument("--policy", default=DEFAULT_POLICY)
    parser.add_argument("--key", action="append", default=[])
    parser.add_argument("--min-total", type=int, default=DEFAULT_MIN_TOTAL)
    args = parser.parse_args()
    if common.install_doh_resolver():
        print("DoH enabled")
    run(args.candidates, args.status, args.policy, set(args.key) or None, args.min_total)


if __name__ == "__main__":
    main()
