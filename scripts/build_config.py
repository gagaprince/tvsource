# -*- coding: utf-8 -*-
"""按探针状态生成 TVBox / 影视仓 config.json。

入选规则（详见 docs/设计.md 第 6 节）：
  alive=true、fail_streak=0、总分 >= 60，按分数降序取前 30；
  pinned 站点只要存活即保底入选；完整分类审计后没有有效分类的站点除外。
  CMS 不引入 jar，网盘搜索使用本项目自建的 HTTP 适配接口。
"""
import argparse
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CANDIDATES = os.path.join(ROOT, "sources", "vod_candidates.json")
DEFAULT_STATUS = os.path.join(ROOT, "sources", "vod_status.json")
DEFAULT_PAN_SOURCES = os.path.join(ROOT, "sources", "pan_sources.json")
DEFAULT_OUTPUT = os.environ.get(
    "TVSOURCE_OUTPUT_PATH", os.path.join(ROOT, "output", "config.json")
)

SCORE_GATE = 60
MAX_SITES = 30
FLAGS = ["youku", "qq", "iqiyi", "mgtv", "bilibili", "letv", "sohu", "xigua", "1905"]


def valid_category_names(state: dict):
    """审计完成时返回有效名称列表；未审计返回 None，保持站点原分类。"""
    audit = state.get("category_audit") or {}
    if not audit.get("complete"):
        return None
    names = []
    for category in audit.get("categories") or []:
        name = category.get("name", "")
        if category.get("eligible") and name and name not in names:
            names.append(name)
    return names


def select_sites(candidates: list, status_sites: dict) -> list:
    eligible, pinned = [], []
    for item in candidates:
        if not item.get("enabled", True):
            continue
        state = status_sites.get(item["key"])
        if not state or not state.get("alive") or state.get("fail_streak"):
            continue
        categories = valid_category_names(state)
        if categories is not None and not categories:
            continue
        record = (item, state)
        if item.get("pinned"):
            pinned.append(record)
        elif state.get("score", 0) >= SCORE_GATE:
            eligible.append(record)

    # 同品牌（同名）只保留分数最高的一条；主站失效后备用站自动递补
    best_by_name = {}
    for record in eligible:
        name = record[0]["name"]
        current = best_by_name.get(name)
        if current is None or record[1]["score"] > current[1]["score"]:
            best_by_name[name] = record
    picked = sorted(best_by_name.values(), key=lambda record: record[1]["score"], reverse=True)
    picked = picked[:MAX_SITES]
    selected = {record[0]["key"] for record in picked}
    for record in pinned:
        categories = valid_category_names(record[1])
        if categories is not None and not categories:
            continue
        if record[0]["key"] not in selected and record[0]["name"] not in {
            item["name"] for item, _ in picked
        }:
            picked.append(record)
    return picked


def render(records: list) -> dict:
    sites = []
    for item, state in records:
        search_ok = state.get("search_ok", False)
        site = {
            "key": item["key"],
            "name": item["name"],
            "type": item["type"],
            "api": item["api"],
            "searchable": 1 if search_ok else 0,
            "quickSearch": 1 if search_ok else 0,
            "filterable": 1,
            "timeout": 15,
        }
        categories = valid_category_names(state)
        if categories:
            site["categories"] = categories
        sites.append(site)
    config = {
        "spider": "",
        "sites": sites,
        # lives 在阶段 3 接入 iptv-api 后补充
        "flags": FLAGS,
        "wallpaper": "",
    }
    return config


def render_pan_sites(pan_sources: list, base_url: str) -> list:
    sites = []
    base_url = base_url.rstrip("/")
    disabled_keys = {
        value.strip()
        for value in os.environ.get("TVSOURCE_DISABLED_PAN_KEYS", "").split(",")
        if value.strip()
    }
    for item in pan_sources:
        if not item.get("enabled", True) or item.get("key") in disabled_keys:
            continue
        if item.get("mode") == "spider":
            jar = item.get("jar", "")
            search_path = item.get("search_path", "/pan/sopan?drive=quark")
            if not jar.startswith("/") or not search_path.startswith("/"):
                raise ValueError(f"Jar 与搜索路径必须以 / 开头：{item.get('key')}")
            ext = {
                "base": base_url,
                "search": base_url + search_path,
                "resolve": base_url + "/api/pan/resolve",
            }
            if item.get("search_mode") == "wogg":
                ext["mode"] = "wogg"
                ext["woggBase"] = item.get("wogg_base", "https://www.wogg.net")
            sites.append(
                {
                    "key": item["key"],
                    "name": item["name"],
                    "type": 3,
                    "api": item.get("api", "csp_TvSourcePan"),
                    "jar": base_url + jar,
                    "ext": json.dumps(ext, ensure_ascii=False, separators=(",", ":")),
                    "searchable": 1,
                    "quickSearch": 1,
                    "filterable": 0,
                    "timeout": int(item.get("timeout", 45)),
                }
            )
            continue
        path = item.get("path", "")
        if not path.startswith("/"):
            raise ValueError(f"网盘源 path 必须以 / 开头：{item.get('key')}")
        sites.append(
            {
                "key": item["key"],
                "name": item["name"],
                "type": 1,
                "api": base_url + path,
                "searchable": 1,
                "quickSearch": 1,
                "filterable": 0,
                "timeout": int(item.get("timeout", 30)),
            }
        )
    return sites


def render_rank_site(base_url: str) -> dict:
    return {
        "key": "rank_custom",
        "name": "自制榜单",
        "type": 1,
        "api": base_url.rstrip("/") + "/rank/cms",
        "indexs": 1,
        "searchable": 0,
        "quickSearch": 0,
        "filterable": 0,
        "timeout": 10,
    }


def sync_static_assets(destination: str, source_dir: str = ""):
    source = source_dir or os.path.join(ROOT, "output")
    destination = os.path.abspath(destination)
    if os.path.realpath(source) == os.path.realpath(destination):
        return
    os.makedirs(destination, exist_ok=True)
    for relative in ("landing.html", "jar"):
        source_path = os.path.join(source, relative)
        if not os.path.exists(source_path):
            continue
        if os.path.isfile(source_path):
            targets = [(source_path, os.path.join(destination, relative))]
        else:
            target_dir = os.path.join(destination, relative)
            os.makedirs(target_dir, exist_ok=True)
            targets = [
                (os.path.join(source_path, name), os.path.join(target_dir, name))
                for name in os.listdir(source_path)
                if not name.startswith("._")
                and os.path.isfile(os.path.join(source_path, name))
            ]
        for source_file, target_file in targets:
            temporary = target_file + ".tmp"
            shutil.copy2(source_file, temporary)
            os.replace(temporary, target_file)


def main() -> None:
    parser = argparse.ArgumentParser(description="生成 TVBox config.json")
    parser.add_argument("--candidates", default=DEFAULT_CANDIDATES)
    parser.add_argument("--status", default=DEFAULT_STATUS)
    parser.add_argument("--pan-sources", default=DEFAULT_PAN_SOURCES)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--base-url",
        default=os.environ.get("TVSOURCE_BASE_URL", "http://127.0.0.1:8931"),
        help="网盘搜索适配器的外部访问地址，例如 http://192.168.1.23:8931",
    )
    args = parser.parse_args()

    candidates = json.load(open(args.candidates, encoding="utf-8"))
    if not os.path.exists(args.status):
        raise SystemExit("缺少探针状态文件，请先运行 probe_vod.py")
    status_sites = json.load(open(args.status, encoding="utf-8"))["sites"]
    pan_sources = []
    if os.path.exists(args.pan_sources):
        pan_sources = json.load(open(args.pan_sources, encoding="utf-8"))

    records = select_sites(candidates, status_sites)
    if not records:
        raise SystemExit("没有达到入选标准的站点，拒绝生成空配置")
    config = render(records)
    config["sites"].insert(0, render_rank_site(args.base_url))
    config["sites"].extend(render_pan_sites(pan_sources, args.base_url))
    output_path = os.path.abspath(args.output)
    common.atomic_write(output_path, json.dumps(config, ensure_ascii=False, indent=2))
    os.chmod(output_path, 0o644)
    sync_static_assets(os.path.dirname(output_path))

    print(f"已生成 {args.output}：{len(config['sites'])} 个站点")
    for item, state in records:
        print(
            f"  {state['score']:>5}分 {state['latency_ms_p50']:>6}ms "
            f"{'[ pinned ]' if item.get('pinned') else '         '} {item['name']}"
        )


if __name__ == "__main__":
    main()
