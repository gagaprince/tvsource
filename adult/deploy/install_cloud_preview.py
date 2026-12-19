#!/usr/bin/env python3

import argparse
import datetime as dt
import hashlib
import html
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time
import urllib.parse

DOMAIN = "tv.gagaprince.top"
OLD_NGINX = Path("/etc/nginx/conf.d/tvsource.conf")
OLD_SOURCE_PATH = Path("/etc/tvsource/source_path")
ETC_DIR = Path("/etc/tvsource-adult")
SOURCE_PATH = ETC_DIR / "source_path"
NGINX_DIR = Path("/etc/nginx/tvsource-adult")
NGINX_LOCATIONS = NGINX_DIR / "locations.conf"
ZONE_PATH = Path("/etc/nginx/conf.d/tvsource-adult-zone.conf")
OUTPUT_DIR = Path("/var/tvsource-adult/output")
APP_DIR = Path("/opt/tvsource-adult")
SERVICE_PATH = Path("/etc/systemd/system/tvsource-adult.service")
ROLLBACK_DIR = Path("/root/tvsource-rollback")
INCLUDE_LINE = "    include /etc/nginx/tvsource-adult/locations.conf;\n"
MARKER = "    location / {\n        return 404;\n    }\n"
CUSTOM_RELAYS = {
    "a18_51hub": ("csp_TvSource51Hub", "hub51", "ai-duanju"),
    "a18_huangtao": ("csp_TvSourceHuangTao", "huangtao", "ai-duanju"),
    "a18_91crdjai": ("csp_TvSource91Crd", "crd91", "duanju"),
    "a18_beer": ("csp_TvSourceBeer", "beer", "category/cbdj"),
}


def run(command):
    return subprocess.run(command, capture_output=True, text=True)


def request(path, user_agent="okhttp/4.12.0", timeout=20):
    result = subprocess.run([
        "curl", "-skS", "--resolve", "%s:443:127.0.0.1" % DOMAIN,
        "--max-time", str(timeout), "-A", user_agent, "-w", "\n%{http_code}",
        "https://%s%s" % (DOMAIN, path),
    ], capture_output=True)
    if result.returncode:
        raise RuntimeError("local HTTPS request failed")
    body, separator, status = result.stdout.rpartition(b"\n")
    if not separator or not status.isdigit():
        raise RuntimeError("invalid HTTPS response")
    return int(status), body


def read_source_path(path):
    value = path.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"/[A-Za-z0-9_-]{3,80}", value):
        raise RuntimeError("invalid source path format")
    return value


def write_private(path, content):
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    descriptor = os.open(str(path), flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(path, 0o600)


def install_file(source, destination, mode):
    temporary = destination.with_name("." + destination.name + ".tmp")
    shutil.copyfile(source, temporary)
    os.chmod(temporary, mode)
    os.replace(temporary, destination)


def nginx_test(*source_paths):
    result = run(["nginx", "-t"])
    if result.returncode:
        output = result.stdout + result.stderr
        for source_path in source_paths:
            output = output.replace(source_path, "<REDACTED>")
        raise RuntimeError("nginx test failed: " + output[-2000:])


def reload_nginx():
    result = run(["systemctl", "reload", "nginx"])
    if result.returncode:
        raise RuntimeError("nginx reload failed")


def custom_jar_names(document, source_path):
    origin = "https://%s%s" % (DOMAIN, source_path)
    custom = [site for site in document.get("sites") or [] if site.get("type") == 3]
    if not custom:
        if document.get("spider"):
            raise RuntimeError("pure CMS cloud config must not set global spider")
        return []
    names = set()
    for site in custom:
        key = site.get("key", "")
        if key not in CUSTOM_RELAYS:
            raise RuntimeError("custom site is not allowed in cloud deployment: %s" % key)
        api, relay, _ = CUSTOM_RELAYS[key]
        jar = site.get("jar", "")
        match = re.fullmatch(
            r"tvsource-(?:51hub|custom)-v[0-9]+\.jar",
            os.path.basename(urllib.parse.urlsplit(jar).path),
        )
        if (
            site.get("api") != api
            or not match
            or jar != origin + "/jar/" + match.group(0)
            or document.get("spider") != jar
        ):
            raise RuntimeError("custom Jar URL or preload spider does not match cloud entry")
        try:
            ext = json.loads(site.get("ext", ""))
        except ValueError as exc:
            raise RuntimeError("custom site ext is invalid") from exc
        if ext.get("base") != origin + "/" + relay or ext.get("imageProxy") is not True:
            raise RuntimeError("custom relay base or image proxy does not match cloud entry")
        names.add(match.group(0))
    return sorted(names)


def install_application(args):
    code = Path(args.code)
    if not (code / "scripts" / "serve.py").is_file():
        raise RuntimeError("uploaded application code is incomplete")
    (APP_DIR / "scripts").mkdir(mode=0o755, parents=True, exist_ok=True)
    (APP_DIR / "sources").mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chmod(APP_DIR, 0o755)
    for source in (code / "scripts").glob("*.py"):
        install_file(source, APP_DIR / "scripts" / source.name, 0o644)
    for name in ("vod_candidates.json", "category_policy.json", "custom_sites.json"):
        source = code / "sources" / name
        if not source.is_file():
            raise RuntimeError("required policy file is missing")
        install_file(source, APP_DIR / "sources" / name, 0o644)

    if run(["id", "tvsource-adult"]).returncode:
        result = run([
            "useradd", "--system", "--no-create-home", "--home-dir", "/nonexistent",
            "--shell", "/usr/sbin/nologin", "tvsource-adult",
        ])
        if result.returncode:
            raise RuntimeError("failed to create isolated service account")
    install_file(args.service, SERVICE_PATH, 0o644)
    for command in (
        ["systemctl", "daemon-reload"],
        ["systemctl", "enable", "tvsource-adult.service"],
        ["systemctl", "restart", "tvsource-adult.service"],
    ):
        result = run(command)
        if result.returncode:
            raise RuntimeError("adult relay service setup failed")

    for _ in range(30):
        result = run([
            "curl", "-fsS", "--max-time", "2", "http://127.0.0.1:8940/healthz",
        ])
        if result.returncode == 0 and '"ok": true' in result.stdout:
            return
        time.sleep(0.25)
    raise RuntimeError("adult relay service did not become healthy")


def install_jars(directory, names):
    jar_dir = OUTPUT_DIR / "jar"
    jar_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
    result = {}
    for name in names:
        source = Path(directory) / name
        if not source.is_file():
            raise RuntimeError("referenced Jar was not uploaded")
        body = source.read_bytes()
        if not body.startswith(b"PK"):
            raise RuntimeError("referenced Jar is not a valid archive")
        install_file(source, jar_dir / name, 0o644)
        result[name] = hashlib.sha256(body).digest()
    return result


def verify_custom_site(source_path, key, image_hosts):
    _, relay, category = CUSTOM_RELAYS[key]
    status, body = request(source_path + "/%s/%s/" % (relay, category), timeout=45)
    if status != 200 or len(body) < 1000:
        raise RuntimeError("public %s category route validation failed" % key)
    text = html.unescape(body.decode("utf-8", "replace"))
    match = None
    for image_host in image_hosts:
        match = re.search(r"https://%s/[^\"'<>\s]+" % re.escape(image_host), text)
        if match:
            break
    if not match:
        raise RuntimeError("could not find a %s cover for image validation" % key)
    query = urllib.parse.urlencode({"url": match.group(0)})
    status, image = request(source_path + "/%s/image?" % relay + query, timeout=30)
    if status != 200 or not (
        image.startswith(b"\xff\xd8\xff")
        or image.startswith(b"\x89PNG\r\n\x1a\n")
        or image.startswith((b"GIF87a", b"GIF89a"))
        or (len(image) >= 12 and image[:4] == b"RIFF" and image[8:12] == b"WEBP")
    ):
        raise RuntimeError("public %s cover decryption validation failed" % key)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--landing", required=True)
    parser.add_argument("--template", required=True)
    parser.add_argument("--zone", required=True)
    parser.add_argument("--code", required=True)
    parser.add_argument("--jars", required=True)
    parser.add_argument("--service", required=True)
    args = parser.parse_args()

    expected_document = json.loads(Path(args.config).read_text(encoding="utf-8"))
    expected_count = len(expected_document.get("sites") or [])
    if not 1 <= expected_count <= 20:
        raise SystemExit("cloud preview config must contain 1-20 sites")

    old_path = read_source_path(OLD_SOURCE_PATH)
    old_status, old_before = request(old_path + "/config.json")
    if old_status != 200 or not old_before:
        raise SystemExit("old source config is unavailable; aborting without changes")

    ETC_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(ETC_DIR, 0o700)
    if SOURCE_PATH.exists():
        new_path = read_source_path(SOURCE_PATH)
    else:
        new_path = "/" + secrets.token_hex(16)
        write_private(SOURCE_PATH, new_path + "\n")
    if new_path == old_path or new_path.startswith(old_path + "/") or old_path.startswith(new_path + "/"):
        raise SystemExit("new source path must be independent from old path")
    jar_names = custom_jar_names(expected_document, new_path)

    OUTPUT_DIR.mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chmod(OUTPUT_DIR, 0o755)
    install_application(args)
    jar_hashes = install_jars(args.jars, jar_names)
    install_file(args.config, OUTPUT_DIR / "config.json", 0o644)
    install_file(args.landing, OUTPUT_DIR / "landing.html", 0o644)
    shutil.copyfile(args.zone, ZONE_PATH)
    os.chmod(ZONE_PATH, 0o644)

    NGINX_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(NGINX_DIR, 0o700)
    template = Path(args.template).read_text(encoding="utf-8")
    locations = template.replace("__SOURCE_PATH__", new_path).replace(
        "__OUTPUT_DIR__", str(OUTPUT_DIR)
    )
    write_private(NGINX_LOCATIONS, locations)

    original_nginx = OLD_NGINX.read_bytes()
    original_mode = OLD_NGINX.stat().st_mode
    nginx_text = original_nginx.decode("utf-8")

    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = ROLLBACK_DIR / timestamp
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / "tvsource.conf"
    backup_path.write_bytes(original_nginx)
    os.chmod(backup_path, 0o600)

    if INCLUDE_LINE not in nginx_text:
        if nginx_text.count(MARKER) != 1:
            raise SystemExit("cannot uniquely locate old HTTPS fallback location")
        nginx_text = nginx_text.replace(MARKER, INCLUDE_LINE + MARKER, 1)
        temporary = OLD_NGINX.with_name(".tvsource.conf.adult.tmp")
        temporary.write_text(nginx_text, encoding="utf-8")
        os.chmod(temporary, OLD_NGINX.stat().st_mode)
        os.replace(temporary, OLD_NGINX)

    try:
        nginx_test(old_path, new_path)
        reload_nginx()
        time.sleep(0.5)

        old_status, old_after = request(old_path + "/config.json")
        if old_status != 200 or hashlib.sha256(old_after).digest() != hashlib.sha256(old_before).digest():
            raise RuntimeError("old source config changed or became unavailable")

        new_status, new_body = request(new_path + "/config.json")
        if new_status != 200:
            raise RuntimeError("new config returned HTTP %s" % new_status)
        document = json.loads(new_body)
        sites = document.get("sites") or []
        if len(sites) != expected_count or any(
            not str(site.get("key", "")).startswith("a18_") for site in sites
        ):
            raise RuntimeError("new config content validation failed")

        for name, digest in jar_hashes.items():
            jar_status, jar_body = request(new_path + "/jar/" + name)
            if jar_status != 200 or hashlib.sha256(jar_body).digest() != digest:
                raise RuntimeError("public Jar validation failed")
        custom_keys = [
            site.get("key") for site in sites if site.get("type") == 3
        ]
        custom_document = json.loads(
            (APP_DIR / "sources" / "custom_sites.json").read_text(encoding="utf-8")
        )
        custom_image_hosts = {
            item.get("key"): item.get("image_hosts") or []
            for item in custom_document.get("sites") or []
        }
        for key in custom_keys:
            verify_custom_site(new_path, key, custom_image_hosts.get(key) or [])

        app_status, app_body = request(new_path + "/tv")
        if app_status != 200 or b'"sites"' not in app_body:
            raise RuntimeError("new /tv App entry validation failed")

        browser_status, landing = request(
            new_path + "/tv", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
        )
        if browser_status != 200 or "订阅服务".encode("utf-8") not in landing:
            raise RuntimeError("new browser landing validation failed")

        missing_status, _ = request(new_path + "/not-found")
        if missing_status != 404:
            raise RuntimeError("unlisted new path did not return 404")
        cms_status, _ = request(new_path + "/cms/a18_51hub")
        if cms_status != 404:
            raise RuntimeError("unlisted CMS relay path is publicly reachable")
    except Exception as exc:
        OLD_NGINX.write_bytes(original_nginx)
        os.chmod(OLD_NGINX, original_mode)
        try:
            nginx_test(old_path, new_path)
            reload_nginx()
        except Exception:
            pass
        raise SystemExit("cloud deployment rolled back: %s" % exc)

    verified = ",".join(sorted(custom_keys)) if custom_keys else "not-present"
    print(
        "CLOUD_DEPLOY_OK sites=%s old_config_unchanged=yes new_entry_verified=yes custom_verified=%s"
        % (expected_count, verified)
    )
    print("nginx_backup=%s" % backup_dir)


if __name__ == "__main__":
    main()
