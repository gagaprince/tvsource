# -*- coding: utf-8 -*-
"""Adult source pipeline HTTP and file helpers."""

import ipaddress
import json
import os
import socket
import ssl
import tempfile
import time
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

_BLOCKED_IPV4 = [
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
    "192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24",
    "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
]
_BLOCKED_IPV6 = [
    "::1/128", "::/128", "fc00::/7", "fe80::/10", "ff00::/8", "2001:db8::/32",
]


class SSRFError(ValueError):
    pass


def idna_encode(url):
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname
    if not host:
        return url
    try:
        host.encode("ascii")
        return url
    except UnicodeError:
        netloc = parts.netloc.replace(host, host.encode("idna").decode())
        return urllib.parse.urlunsplit(
            (parts.scheme, netloc, parts.path, parts.query, parts.fragment)
        )


def is_public_ip(value):
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv4Address):
        return not any(address in ipaddress.ip_network(net) for net in _BLOCKED_IPV4)
    if address.ipv4_mapped:
        return is_public_ip(str(address.ipv4_mapped))
    return not any(address in ipaddress.ip_network(net) for net in _BLOCKED_IPV6)


def assert_public_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise SSRFError("only http/https is allowed")
    if not parts.hostname:
        raise SSRFError("missing host")
    if parts.username or parts.password:
        raise SSRFError("credentials in URL are not allowed")
    try:
        infos = socket.getaddrinfo(
            parts.hostname, parts.port or (443 if parts.scheme == "https" else 80),
            proto=socket.IPPROTO_TCP,
        )
    except socket.gaierror as exc:
        raise SSRFError("DNS failed for %s: %s" % (parts.hostname, exc)) from exc
    for info in infos:
        if not is_public_ip(info[4][0]):
            raise SSRFError("target resolves to a restricted address")


def _doh_lookup(hostname):
    if hostname in _doh_cache:
        return _doh_cache[hostname]
    query = DOH_ENDPOINT + "?name=" + urllib.parse.quote(hostname) + "&type=A"
    request = urllib.request.Request(query, headers={"accept": "application/dns-json"})
    with urllib.request.urlopen(request, timeout=8) as response:
        payload = json.load(response)
    addresses = [
        answer["data"] for answer in payload.get("Answer", [])
        if answer.get("type") == 1
    ]
    if not addresses:
        raise socket.gaierror("DoH returned no A record for %s" % hostname)
    _doh_cache[hostname] = addresses
    return addresses


def _doh_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    try:
        ipaddress.ip_address(host)
        return _original_getaddrinfo(host, port, family, type, proto, flags)
    except ValueError:
        pass
    if host == DOH_HOST:
        return _original_getaddrinfo(host, port, family, type, proto, flags)
    addresses = _doh_lookup(host)
    return [
        (socket.AF_INET, socket.SOCK_STREAM, proto or socket.IPPROTO_TCP, "", (address, port or 0))
        for address in addresses
    ]


def install_doh_resolver():
    if not DOH_ENDPOINT:
        return False
    socket.getaddrinfo = _doh_getaddrinfo
    return True


def http_get(url, timeout=TIMEOUT, headers=None):
    safe_url = idna_encode(url)
    assert_public_url(safe_url)
    request_headers = {"User-Agent": UA}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(safe_url, headers=request_headers)
    context = ssl.create_default_context()
    started = time.time()
    try:
        response = urllib.request.urlopen(request, timeout=timeout, context=context)
        status = response.status
        body = response.read(MAX_BYTES)
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read(MAX_BYTES)
    elapsed = round((time.time() - started) * 1000)
    return status, body, elapsed


def parse_json(text):
    text = text.lstrip("\ufeff").strip()
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("//")]
    text = "\n".join(lines)
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder(strict=False)
        value, _ = decoder.raw_decode(text)
        return value


def looks_like_xml(text):
    return text.lstrip()[:1] == "<"


def atomic_write(path, content):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise
