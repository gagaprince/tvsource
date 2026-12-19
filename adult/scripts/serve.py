# -*- coding: utf-8 -*-
"""Serve adult config files and a narrowly scoped local metadata relay."""

import argparse
import html
import json
import os
import re
import sys
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cms
import common
import crd91
import beer
import hub51
import huangtao

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUTPUT = os.path.join(ROOT, "output")
DEFAULT_CANDIDATES = os.path.join(ROOT, "sources", "vod_candidates.json")
DEFAULT_POLICY = os.path.join(ROOT, "sources", "category_policy.json")
DEFAULT_CUSTOM_SITES = os.path.join(ROOT, "sources", "custom_sites.json")


class RelayRegistry:
    def __init__(self, candidates_path, policy_path):
        candidates = json.load(open(candidates_path, encoding="utf-8"))
        policy_document = json.load(open(policy_path, encoding="utf-8"))
        self.candidates = {
            item["key"]: item for item in candidates
            if item.get("enabled", True) and item["key"].startswith("a18_")
        }
        self.policies = policy_document.get("sites") or {}

    def upstream_url(self, key, query):
        candidate = self.candidates.get(key)
        site_policy = self.policies.get(key)
        if not candidate or not site_policy:
            raise ValueError("unknown relay site")
        if not query:
            return candidate["api"]
        allowed = {"ac", "t", "pg", "ids", "f"}
        if set(query) - allowed:
            raise ValueError("unsupported query parameter")

        def single(name):
            values = query.get(name)
            if values is None:
                return None
            if len(values) != 1:
                raise ValueError("repeated query parameter")
            return values[0]

        action = single("ac")
        if action not in ("list", "detail", "videolist"):
            raise ValueError("unsupported action")
        category_id = single("t")
        ids = single("ids")
        if category_id is not None:
            if str(category_id) not in site_policy.get("categories", {}):
                raise ValueError("category is not allowed")
        elif ids is None and action != "list":
            raise ValueError("category or detail id is required")
        page = single("pg") or "1"
        if not page.isdigit() or not 1 <= int(page) <= 1000000:
            raise ValueError("invalid page")
        if ids is not None and (not ids or len(ids) > 2000 or category_id is not None):
            raise ValueError("invalid detail id request")
        filters = single("f")
        if filters is not None:
            if len(filters) > 4096:
                raise ValueError("filter is too large")
            parsed = json.loads(filters)
            if not isinstance(parsed, dict):
                raise ValueError("invalid filter")

        pairs = [("ac", action)]
        if category_id is not None:
            pairs.append(("t", category_id))
        if ids is not None:
            pairs.append(("ids", ids))
        pairs.append(("pg", page))
        if filters:
            pairs.append(("f", filters))
        return cms.join_api(candidate["api"], urllib.parse.urlencode(pairs))


class CustomSiteRegistry:
    MODULES = {
        "hub51": hub51,
        "huangtao": huangtao,
        "crd91": crd91,
        "beer": beer,
    }

    def __init__(self, custom_sites_path):
        with open(custom_sites_path, encoding="utf-8") as handle:
            document = json.load(handle)
        self.sites = {}
        for item in document.get("sites") or []:
            prefix = item.get("relay_path")
            if not item.get("enabled", True) or prefix not in self.MODULES:
                continue
            origin = item.get("site", "")
            parts = urllib.parse.urlsplit(origin)
            if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
                raise ValueError("invalid custom upstream for %s" % item.get("key"))
            image_hosts = item.get("image_hosts")
            if image_hosts is not None and (
                not isinstance(image_hosts, list)
                or not image_hosts
                or any(not isinstance(host, str) or not host for host in image_hosts)
            ):
                raise ValueError("invalid image hosts for %s" % item.get("key"))
            module = self.MODULES[prefix]
            self.sites[prefix] = {
                "origin": origin.rstrip("/"),
                "image_hosts": set(image_hosts or module.IMAGE_HOSTS),
                "module": module,
            }


def _xml_value(block, tag):
    match = re.search(
        r"<%s\b[^>]*>(.*?)</%s>" % (re.escape(tag), re.escape(tag)),
        block, re.S | re.I,
    )
    if not match:
        return ""
    value = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", match.group(1), flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def filter_response(candidate, site_policy, body):
    """Drop rows and classes outside the approved category set."""
    text = body.decode("utf-8", "replace")
    categories = site_policy.get("categories") or {}
    allowed_ids = {str(category_id) for category_id in categories}
    allowed_names = {str(name) for name in categories.values()}

    if candidate["type"] == 1 and not common.looks_like_xml(text.lstrip()):
        data = common.parse_json(text)
        if not isinstance(data, dict):
            raise ValueError("upstream root is not an object")
        classes = data.get("class")
        if isinstance(classes, list):
            data["class"] = [
                item for item in classes
                if isinstance(item, dict) and str(item.get("type_id", "")) in allowed_ids
            ]
        rows = data.get("list")
        if isinstance(rows, list):
            filtered = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                type_id = row.get("type_id", row.get("tid"))
                type_name = row.get("type_name")
                if type_id is not None and str(type_id) in allowed_ids:
                    filtered.append(row)
                elif type_id is None and type_name in allowed_names:
                    filtered.append(row)
            data["list"] = filtered
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def keep_video(match):
        block = match.group(0)
        category_id = _xml_value(block, "tid")
        if not category_id:
            category_id = _xml_value(block, "type_id")
        return block if category_id in allowed_ids else ""

    filtered = re.sub(
        r"<video\b[^>]*>.*?</video\s*>", keep_video, text, flags=re.S | re.I
    )

    def keep_class(match):
        attributes = match.group(1)
        id_match = re.search(r"\bid=[\"']([^\"']+)[\"']", attributes, re.I)
        return match.group(0) if id_match and id_match.group(1) in allowed_ids else ""

    filtered = re.sub(
        r"<(?:ty|type)\b([^>]*)>.*?</(?:ty|type)\s*>",
        keep_class, filtered, flags=re.S | re.I,
    )
    return filtered.encode("utf-8")


class AdultStaticHandler(SimpleHTTPRequestHandler):
    registry = None
    custom_registry = None

    def __init__(self, *args, **kwargs):
        directory = kwargs.pop("directory", DEFAULT_OUTPUT)
        super().__init__(*args, directory=directory, **kwargs)

    def send_bytes(self, status, body, content_type, cache_control="no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def handle_relay(self, path):
        prefix = "/cms/"
        if not path.startswith(prefix):
            return False
        key = path[len(prefix):].strip("/")
        if not key or "/" in key:
            self.send_bytes(404, b"not found", "text/plain; charset=utf-8")
            return True
        try:
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=False)
            upstream = self.registry.upstream_url(key, query)
            status, body, _ = common.http_get(
                upstream, timeout=20, headers={"User-Agent": "okhttp/4.12.0"}
            )
            if status != 200:
                self.send_bytes(502, b"upstream unavailable", "text/plain; charset=utf-8")
                return True
            candidate = self.registry.candidates[key]
            site_policy = self.registry.policies[key]
            body = filter_response(candidate, site_policy, body)
            text = body.decode("utf-8", "replace")
            is_xml = candidate["type"] == 0 or common.looks_like_xml(text)
            content_type = "application/xml; charset=utf-8" if is_xml else "application/json; charset=utf-8"
            self.send_bytes(200, body, content_type)
        except ValueError as exc:
            self.send_bytes(400, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
        except Exception as exc:
            sys.stderr.write("relay %s failed: %s\n" % (key, type(exc).__name__))
            self.send_bytes(502, b"upstream request failed", "text/plain; charset=utf-8")
        return True

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/healthz":
            body = json.dumps({"ok": True, "source": "adult"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith("/cms/"):
            self.handle_relay(path)
            return
        prefix = path[1:].split("/", 1)[0] if path.startswith("/") else ""
        if prefix in self.custom_registry.sites:
            self.handle_custom(prefix, path, parsed.query)
            return
        super().do_GET()

    def handle_custom(self, prefix, path, query):
        settings = self.custom_registry.sites[prefix]
        module = settings["module"]
        origin = settings["origin"]
        image_path = "/" + prefix + "/image"
        try:
            if path == image_path:
                upstream, referer, _ = hub51.build_image_upstream(
                    query, upstream=origin, image_hosts=settings["image_hosts"]
                )
            else:
                upstream, referer, content_type = module.build_upstream(
                    path, query, upstream=origin
                )
            method = "GET"
            data = None
            if prefix in ("huangtao", "crd91") and module.is_playback(path):
                method = "POST"
                data = b"{}"
            status, body = hub51.fetch(
                upstream, referer, proxy=hub51.proxy_from_environment(),
                allow_redirects=path != image_path, method=method, data=data,
            )
            if status != 200:
                self.send_bytes(status if status == 404 else 502,
                                b"upstream unavailable", "text/plain; charset=utf-8")
                return
            if path == image_path:
                body = hub51.decode_image(body)
                content_type = hub51.image_content_type(body)
                self.send_bytes(
                    200, body, content_type,
                    cache_control="private, max-age=86400",
                )
            else:
                self.send_bytes(200, body, content_type)
        except hub51.Rejected as exc:
            self.send_bytes(400, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
        except Exception as exc:
            sys.stderr.write("%s relay failed: %s\n" % (prefix, type(exc).__name__))
            self.send_bytes(502, b"upstream request failed", "text/plain; charset=utf-8")

    def do_HEAD(self):
        path = urlsplit(self.path).path
        if path.startswith("/cms/"):
            self.handle_relay(path)
            return
        super().do_HEAD()

    def end_headers(self):
        if urlsplit(self.path).path.endswith(".json"):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, format_string, *args):
        path = urlsplit(self.path).path
        sys.stderr.write("%s %s\n" % (self.command, path))


def main():
    parser = argparse.ArgumentParser(description="Serve isolated adult config files")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8940)
    parser.add_argument("--directory", default=DEFAULT_OUTPUT)
    parser.add_argument("--candidates", default=DEFAULT_CANDIDATES)
    parser.add_argument("--policy", default=DEFAULT_POLICY)
    parser.add_argument("--custom-sites", default=DEFAULT_CUSTOM_SITES)
    args = parser.parse_args()
    AdultStaticHandler.registry = RelayRegistry(args.candidates, args.policy)
    AdultStaticHandler.custom_registry = CustomSiteRegistry(args.custom_sites)
    handler = lambda *handler_args, **kwargs: AdultStaticHandler(
        *handler_args, directory=args.directory, **kwargs
    )
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print("adult config server: http://%s:%s/ (directory=%s)" % (
        args.host, args.port, args.directory
    ))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
