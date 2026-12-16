# -*- coding: utf-8 -*-
"""同时提供 output/ 静态配置与自建网盘搜索接口。"""
import argparse
import base64
import json
import os
import sys
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import pan_adapter
import rank_web

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_DIR = os.environ.get("TVSOURCE_OUTPUT_DIR", os.path.join(ROOT, "output"))

PAN_ICON = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
<rect width="128" height="128" rx="24" fill="#1769aa"/>
<path d="M36 82c-11 0-19-8-19-18s8-18 18-18c4-13 15-21 29-21 17 0 30 11 33 27 10 1 17 8 17 17 0 10-8 18-19 18H36z" fill="#fff"/>
<path d="M47 65h34M47 77h24" stroke="#1769aa" stroke-width="7" stroke-linecap="round"/>
</svg>"""

PAN_ICON_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAIAAAACACAYAAADDPmHLAAACdklEQVR42u3d27HTQBRE0aNTygES"
    "gxwgIMgBEoMo4PcWxcP2xZpHr/3tsi31np7Rw3IVAABI5LjiQ958+PLDrn6M75/fH0sKIPQ1ZDi"
    "Eni3DIfhsEVr4a/Pa/d/Cz5bgEHz2lNDCz26DFn62BC38bAnarsqmjf7sFmjhZ0vQws+WwBrAGs"
    "DoT24BDaABQAD1HzsNaAANAAKo/9hpQANoABAABAABQAAQAAQAARDCmb4Dvn1698/XvP34lQBpof"
    "/p9bvJcAr+sffYRYRT8NkitPDnfn8CLBDOyhK08LMlaOFnS9DCz5aghZ8tgVPB5VqA0R/cAhqgXA"
    "wysi/87rOdOTyFPm7bZpDhFPz47R0pQgs/e9tPwWe3QQs/uw1a+NkStPDLmUDktkAb/dkStPBNAQ"
    "hugTb6NQAIgNRpoNW/BkC5IWQpZv85lptCg8OvxX4v2MLP/q7WABaBIABip5N2QqT8MGQlg1fYsS"
    "uJelzxfwHOBM41iF7+xbw1gEUgCAACoFwMclyct4h1Magq+lnBLgaFS9B2nlPBcBSwhsUjF2OjPv"
    "vZ7dnukM0+Cjiu/u9g1wXGj/6h1wIsCOfaT+2QKvtwtx1XZ5/raHfOZp/oOmfZ6OTF4ciBcM62E5"
    "JE8KRQ00K5GAQCgAAgAAgAAoAAIAAIAAKAALhagJe3C2E/fs1XA2gAEMA0EFn/GgAEIMAddYG96l8"
    "D4O8CaIG9R/9NDUCCfcO/eQogwZ7hWwPgdgG0wH6j/+4GIMFe4T80BZBgn/CrfvOEkHt49tNE8Py"
    "B2SM+FHOE/1+OAkiwbvivngJMCesG/xQByLBG6JcIQIZ5QwcAoKp+ApurHLq8lFufAAAAAElFTkSu"
    "QmCC"
)


def send_json(handler, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def external_base(handler):
    configured = os.environ.get("TVSOURCE_EXTERNAL_BASE", "").strip().rstrip("/")
    if configured:
        return configured
    forwarded = handler.headers.get("X-Forwarded-Proto", "http").split(",")[0].strip()
    scheme = forwarded if forwarded in ("http", "https") else "http"
    host = handler.headers.get("Host") or "127.0.0.1:8931"
    return scheme + "://" + host


def handle_pan(handler) -> bool:
    parsed = urllib.parse.urlsplit(handler.path)
    path = parsed.path
    if path == "/pan-icon.png":
        handler.send_response(200)
        handler.send_header("Content-Type", "image/png")
        handler.send_header("Content-Length", str(len(PAN_ICON_PNG)))
        handler.send_header("Cache-Control", "public, max-age=86400")
        handler.end_headers()
        handler.wfile.write(PAN_ICON_PNG)
        return True
    if path == "/pan-icon.svg":
        handler.send_response(200)
        handler.send_header("Content-Type", "image/svg+xml")
        handler.send_header("Content-Length", str(len(PAN_ICON)))
        handler.send_header("Cache-Control", "public, max-age=86400")
        handler.end_headers()
        handler.wfile.write(PAN_ICON)
        return True
    if path == "/healthz":
        send_json(handler, 200, {"ok": True})
        return True
    if path == "/api/pan/resolve":
        params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        encoded_id = params.get("id", [""])[0]
        if not encoded_id:
            send_json(handler, 400, {"error": "缺少 id"})
            return True
        try:
            auto_fallback = params.get("auto", ["0"])[0] in ("1", "true", "yes")
            send_json(handler, 200, pan_adapter.resolve_by_id(encoded_id, auto_fallback, external_base(handler)))
        except ValueError as exc:
            send_json(handler, 400, {"error": str(exc)})
        except pan_adapter.UpstreamError as exc:
            send_json(handler, 502, {"error": str(exc)})
        return True
    if path not in (
        "/pan/sopan",
        "/pan/sopan/",
        "/pan/wogg",
        "/pan/wogg/",
    ):
        return False

    params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    base_url = external_base(handler)
    try:
        if params.get("ids"):
            payload = pan_adapter.detail(params["ids"][0], base_url)
        elif params.get("wd", [""])[0].strip():
            try:
                page = max(1, int(params.get("pg", ["1"])[0]))
            except ValueError:
                page = 1
            drive = params.get("drive", [""])[0].strip()
            if path.startswith("/pan/wogg"):
                payload = pan_adapter.search_wogg(params["wd"][0], page, base_url, drive)
            else:
                payload = pan_adapter.search(params["wd"][0], page, base_url, drive)
                pan_adapter.link_health.schedule(
                    [item["vod_id"] for item in payload.get("list", [])]
                )
        else:
            payload = {"class": [], "list": []}
        send_json(handler, 200, payload)
    except ValueError as exc:
        send_json(handler, 400, {"code": 0, "msg": str(exc)})
    except pan_adapter.UpstreamError as exc:
        handler.log_error("pan upstream: %s", exc)
        send_json(handler, 502, {"code": 0, "msg": str(exc)})
    except Exception as exc:
        handler.log_error("pan request failed: %s", type(exc).__name__)
        send_json(handler, 502, {"code": 0, "msg": "网盘搜索暂时不可用，请稍后重试"})
    return True


class TVSourceHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=OUTPUT_DIR, **kwargs)

    def do_GET(self):
        if rank_web.handle_rank(self):
            return
        if handle_pan(self):
            return
        if urllib.parse.urlsplit(self.path).path == "/tv":
            self.path = "/config.json"
        if urllib.parse.urlsplit(self.path).path == "/":
            self.send_error(404)
            return
        super().do_GET()

    def do_POST(self):
        if rank_web.handle_rank(self):
            return
        self.send_error(405)

    def do_HEAD(self):
        if rank_web.handle_rank(self):
            return
        super().do_HEAD()

    def log_message(self, format_string, *args):
        path = urllib.parse.urlsplit(self.path).path
        super().log_message("%s %s", path, args[1] if len(args) > 1 else "")


def main():
    parser = argparse.ArgumentParser(description="tvsource 本地配置与网盘搜索服务")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8931)
    args = parser.parse_args()
    if common.install_doh_resolver():
        print(f"已启用 DoH：{common.DOH_ENDPOINT}")
    server = ThreadingHTTPServer((args.host, args.port), TVSourceHandler)
    print(f"tvsource 服务已启动：http://{args.host}:{args.port}/config.json")
    print(f"网盘搜索接口：http://{args.host}:{args.port}/pan/sopan")
    print(f"玩偶哥哥搜索接口：http://{args.host}:{args.port}/pan/wogg")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
