# -*- coding: utf-8 -*-
"""Probe adult CMS availability without storing titles or play URLs."""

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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CANDIDATES = os.path.join(ROOT, "sources", "vod_candidates.json")
DEFAULT_STATUS = os.path.join(ROOT, "sources", "vod_status.json")
MAX_WORKERS = 6
FAIL_LIMIT = 3
RECOVER_OK = 2


def score_probe(latency_ms, category_count, play_fields):
    latency = max(0.0, min(40.0, 40.0 * (5000 - latency_ms) / 4700.0))
    categories = min(20.0, 20.0 * min(category_count / 10.0, 1.0))
    playback = min(20.0, 20.0 * min(play_fields / 10.0, 1.0))
    stability = 20.0
    return round(latency + categories + playback + stability, 1)


def probe_one(candidate):
    result = {
        "at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "alive": False,
        "latency_ms": None,
        "category_count": 0,
        "category_signature": "",
        "sample_count": 0,
        "play_fields": 0,
        "error": "",
    }
    try:
        status, body, elapsed = common.http_get(
            cms.join_api(candidate["api"], "ac=list"), timeout=12
        )
        cms.ensure_ok(status, "ac=list")
        text = body.decode("utf-8", "replace")
        categories = cms.parse_categories(candidate["type"], text)
        if not categories:
            raise cms.UpstreamError("empty or invalid category list")
        result["category_count"] = len(categories)
        result["category_signature"] = cms.category_signature(categories)

        status, body, detail_elapsed = common.http_get(
            cms.detail_url(candidate["api"], candidate["type"]), timeout=12
        )
        cms.ensure_ok(status, "ac=detail")
        listing = cms.parse_listing(
            candidate["type"], body.decode("utf-8", "replace")
        )
        if listing["item_count"] <= 0:
            raise cms.UpstreamError("empty home listing")
        result.update({
            "alive": True,
            "latency_ms": elapsed,
            "sample_count": listing["item_count"],
            "play_fields": listing["play_fields"],
        })
        result["score"] = score_probe(
            detail_elapsed, len(categories), listing["play_fields"]
        )
    except Exception as exc:
        result["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:180])
        result["score"] = 0.0
    return result


def merge_status(previous, probe):
    was_alive = bool(previous.get("alive"))
    fail_streak = int(previous.get("fail_streak") or 0)
    ok_streak = int(previous.get("ok_streak") or 0)
    if probe["alive"]:
        ok_streak += 1
        fail_streak = 0
        alive = was_alive or not previous or ok_streak >= 1
        if not was_alive and previous and ok_streak < RECOVER_OK:
            alive = False
        category_audit = previous.get("category_audit") or {}
        if (
            category_audit.get("category_signature")
            and category_audit.get("category_signature") != probe["category_signature"]
        ):
            category_audit = {}
        return {
            **probe,
            "fail_streak": 0,
            "ok_streak": ok_streak,
            "alive": alive,
            "last_ok_at": probe["at"],
            "last_error": "",
            "category_audit": category_audit,
        }

    fail_streak += 1
    return {
        **probe,
        "alive": was_alive and fail_streak < FAIL_LIMIT,
        "fail_streak": fail_streak,
        "ok_streak": 0,
        "score": 0.0,
        "last_ok_at": previous.get("last_ok_at"),
        "last_error": probe["error"],
        "category_audit": previous.get("category_audit") or {},
    }


def run(candidates_path, status_path, keys=None):
    candidates = json.load(open(candidates_path, encoding="utf-8"))
    previous_document = {"sites": {}}
    if os.path.exists(status_path):
        previous_document = json.load(open(status_path, encoding="utf-8"))
    previous_sites = previous_document.get("sites") or {}
    selected = [
        item for item in candidates
        if item.get("enabled", True) and (not keys or item["key"] in keys)
    ]
    unknown = set(keys or []) - {item["key"] for item in candidates}
    if unknown:
        raise SystemExit("unknown keys: %s" % ", ".join(sorted(unknown)))

    probes = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(probe_one, item): item for item in selected}
        for future in as_completed(futures):
            item = futures[future]
            try:
                probes[item["key"]] = future.result()
            except Exception as exc:
                probes[item["key"]] = {
                    "alive": False,
                    "error": "%s: %s" % (type(exc).__name__, str(exc)[:180]),
                }

    sites = dict(previous_sites)
    for item in selected:
        key = item["key"]
        previous = previous_sites.get(key) or {}
        sites[key] = merge_status(previous, probes[key])
    document = {
        "last_run": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "sites": sites,
    }
    common.atomic_write(status_path, json.dumps(document, ensure_ascii=False, indent=2))
    return document


def main():
    parser = argparse.ArgumentParser(description="Probe isolated 18+ CMS candidates")
    parser.add_argument("--candidates", default=DEFAULT_CANDIDATES)
    parser.add_argument("--status", default=DEFAULT_STATUS)
    parser.add_argument("--key", action="append", default=[])
    args = parser.parse_args()
    if common.install_doh_resolver():
        print("DoH enabled")
    started = time.time()
    document = run(args.candidates, args.status, set(args.key) or None)
    sites = document["sites"]
    alive = sum(1 for value in sites.values() if value.get("alive"))
    print("probe finished: %s alive records, %.0fs -> %s" % (
        alive, time.time() - started, args.status
    ))
    for key, state in sorted(sites.items()):
        if key in {item["key"] for item in json.load(open(args.candidates, encoding="utf-8"))}:
            print("%s alive=%s fail=%s %s" % (
                key, state.get("alive"), state.get("fail_streak"), state.get("last_error", "")[:100]
            ))


if __name__ == "__main__":
    main()
