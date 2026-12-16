# -*- coding: utf-8 -*-
"""定时采集自动榜单；任何来源失败都保留上一份成功数据。"""
import argparse
import concurrent.futures
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import rank_sources
import rank_store


def run(categories=None, store=None):
    store = store or rank_store.RankStore()
    selected = list(categories or rank_store.AUTOMATIC_IDS)
    invalid = [category for category in selected if category not in rank_store.AUTOMATIC_IDS]
    if invalid:
        raise ValueError("未知榜单分类：" + ",".join(invalid))
    results = {}
    started = time.time()

    def fetch(category):
        return category, rank_sources.fetch_rank(category)

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(selected))) as pool:
        futures = {pool.submit(fetch, category): category for category in selected}
        for future in concurrent.futures.as_completed(futures):
            category = futures[future]
            try:
                category, result = future.result()
                results[category] = result
                print("{}：{} 条（{}）".format(category, len(result["items"]), result["source"]))
                if result.get("warning"):
                    print("{}：已使用备用来源（{}）".format(category, result["warning"]), file=sys.stderr)
            except Exception as exc:
                results[category] = {"items": [], "error": "{}: {}".format(type(exc).__name__, exc)[:500]}
                print("{}：失败，保留旧数据（{}）".format(category, exc), file=sys.stderr)

    store.merge_automatic(results)
    succeeded = sum(1 for result in results.values() if result.get("items"))
    print("榜单发布完成：{}/{} 类成功，用时 {}s".format(succeeded, len(selected), round(time.time() - started)))
    return results


def main():
    parser = argparse.ArgumentParser(description="采集并发布自制榜单")
    parser.add_argument("--category", action="append", choices=rank_store.AUTOMATIC_IDS)
    parser.add_argument("--db", default=rank_store.DEFAULT_DB)
    parser.add_argument("--state", default=rank_store.DEFAULT_STATE)
    parser.add_argument("--output", default=rank_store.DEFAULT_OUTPUT)
    args = parser.parse_args()
    if common.install_doh_resolver():
        print("已启用 DoH：" + common.DOH_ENDPOINT)
    store = rank_store.RankStore(args.db, args.state, args.output)
    results = run(args.category, store)
    if not any(result.get("items") for result in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
