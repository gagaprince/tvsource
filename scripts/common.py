# -*- coding: utf-8 -*-
"""tvsource 公共工具：HTTP 客户端、SSRF 防护、宽容 JSON 解析、原子写入。

仅依赖 Python 标准库，macOS 本地与 Ubuntu VPS 可直接运行。
"""
import ipaddress
import json
import os
import socket
import ssl
import tempfile
import urllib.error
import urllib.parse
import urllib.request

UA = "Mozilla/5.0"
TIMEOUT = 10
MAX_BYTES = 2 * 1024 * 1024
DOH_ENDPOINT = os.environ.get("TVSOURCE_DOH", "").strip()
DOH_HOST = urllib.parse.urlsplit(DOH_ENDPOINT).hostname if DOH_ENDPOINT else None
_original_getaddrinfo = socket.getaddrinfo
_doh_cache = {}

# 显式拦截网段：不使用 ipaddress.is_private，避免把 NAT64/Teredo 合成的
# 2001::/32 全球单播地址误判为私有地址（家用网络 DNS64 环境实测会遇到）。
_BLOCKED_IPV4 = [
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.0.2.0/24",
    "192.88.99.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "198.51.100.0/24",
    "203.0.113.0/24",
    "224.0.0.0/4",
    "240.0.0.0/4",
]
_BLOCKED_IPV6 = ["::1/128", "::/128", "fc00::/7", "fe80::/10", "ff00::/8", "2001:db8::/32"]


class SSRFError(ValueError):
    """目标地址解析到内网或链路本地地址。"""


def idna_encode(url: str) -> str:
    """把 URL 中的中文域名转成 punycode，其他字符保持不变。"""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname
    if host is None:
        return url
    try:
        host.encode("ascii")
        return url
    except UnicodeError:
        netloc = parts.netloc.replace(host, host.encode("idna").decode())
        return urllib.parse.urlunsplit(
            (parts.scheme, netloc, parts.path, parts.query, parts.fragment)
        )


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv4Address):
        return not any(addr in ipaddress.ip_network(net) for net in _BLOCKED_IPV4)
    if addr.ipv4_mapped is not None:
        return is_public_ip(str(addr.ipv4_mapped))
    return not any(addr in ipaddress.ip_network(net) for net in _BLOCKED_IPV6)


def assert_public_url(url: str) -> None:
    """解析域名并拒绝内网/链路本地目标，防止探针被用作 SSRF 跳板。"""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise SSRFError(f"仅允许 http/https：{url}")
    if not parts.hostname:
        raise SSRFError(f"缺少主机名：{url}")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SSRFError(f"域名解析失败：{parts.hostname}（{exc}）") from exc
    for info in infos:
        ip = info[4][0]
        if not is_public_ip(ip):
            raise SSRFError(f"目标 {parts.hostname} 解析到受限地址 {ip}")


def _doh_lookup(hostname: str):
    """通过 DoH JSON 接口查询 A 记录，结果短时缓存。"""
    if hostname in _doh_cache:
        return _doh_cache[hostname]
    query = DOH_ENDPOINT + "?name=" + urllib.parse.quote(hostname) + "&type=A"
    request = urllib.request.Request(query, headers={"accept": "application/dns-json"})
    with urllib.request.urlopen(request, timeout=8) as response:
        payload = json.load(response)
    ips = [answer["data"] for answer in payload.get("Answer", []) if answer.get("type") == 1]
    if not ips:
        raise socket.gaierror(f"DoH 未返回 {hostname} 的 A 记录")
    _doh_cache[hostname] = ips
    return ips


def _doh_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    try:
        ipaddress.ip_address(host)
        return _original_getaddrinfo(host, port, family, type, proto, flags)
    except ValueError:
        pass
    # DoH 端点自身必须走系统 DNS，否则会为了解析 DoH 服务器而递归调用 DoH。
    if host == DOH_HOST:
        return _original_getaddrinfo(host, port, family, type, proto, flags)
    ips = _doh_lookup(host)
    return [
        (socket.AF_INET, socket.SOCK_STREAM, proto or socket.IPPROTO_TCP, "", (ip, port or 0))
        for ip in ips
    ]


def install_doh_resolver() -> bool:
    """环境变量 TVSOURCE_DOH 指向 DoH JSON 接口时启用，用于本地 DNS 污染环境。

    例如：TVSOURCE_DOH=https://dns.alidns.com/resolve
    """
    if not DOH_ENDPOINT:
        return False
    socket.getaddrinfo = _doh_getaddrinfo
    return True


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_request(
    url: str,
    method: str = "GET",
    data=None,
    headers=None,
    timeout: int = TIMEOUT,
    allow_redirects: bool = True,
):
    """发起 HTTP 请求，返回 (status, bytes, elapsed_ms, response_headers)。

    - 自动 IDN 编码与 SSRF 拦截
    - 响应体最多读取 MAX_BYTES
    - HTTP 4xx/5xx 也返回状态码，不抛异常；网络类错误抛 urllib 异常
    - allow_redirects=False 时，3xx 作为普通响应返回，便于读取 Location
    """
    safe_url = idna_encode(url)
    assert_public_url(safe_url)
    request_headers = {"User-Agent": UA}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(
        safe_url, data=data, method=method, headers=request_headers
    )
    context = ssl.create_default_context()
    import time

    started = time.time()
    opener = urllib.request.build_opener() if allow_redirects else urllib.request.build_opener(_NoRedirect)
    try:
        response = opener.open(request, timeout=timeout)
        status = response.status
        body = response.read(MAX_BYTES)
        response_headers = response.headers
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read(MAX_BYTES)
        response_headers = exc.headers
    elapsed = round((time.time() - started) * 1000)
    return status, body, elapsed, response_headers


def http_get(url: str, timeout: int = TIMEOUT, headers=None):
    """GET 便捷封装，返回 (status, bytes, elapsed_ms)。"""
    status, body, elapsed, _ = http_request(url, headers=headers, timeout=timeout)
    return status, body, elapsed


def parse_lenient_json(text: str):
    """宽容解析：去 BOM、剔除 // 行注释，兼容多段 JSON 拼接时取首段。"""
    text = text.lstrip("﻿").strip()
    lines = [ln for ln in text.split("\n") if not ln.lstrip().startswith("//")]
    text = "\n".join(lines)
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder(strict=False)
        obj, _ = decoder.raw_decode(text)
        return obj


def looks_like_xml(text: str) -> bool:
    return text.lstrip()[:1] == "<"


def atomic_write(path: str, content: str) -> None:
    """临时文件 + os.replace 原子替换，避免外部读到半截内容。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
