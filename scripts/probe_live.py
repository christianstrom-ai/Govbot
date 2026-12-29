#!/usr/bin/env python3
"""Fetch live diary frontend/API, optionally through SOCKS5. Probe only."""

from __future__ import annotations

import json
import os
import re
import socket
import ssl
import struct
import sys
import urllib.parse
from datetime import date, timedelta

FRONTEND = "https://webbdiarium.mprt.se/"
API = "https://webbdiarium.mediemyndigheten.se:8443/api/"
SOCKS = os.environ.get("DIARY_SOCKS", "")


def socks_socket(host: str, port: int, timeout: float = 40) -> socket.socket:
    if not SOCKS:
        s = socket.create_connection((host, port), timeout=timeout)
        return s
    proxy_host, proxy_port_s = SOCKS.split(":")
    s = socket.create_connection((proxy_host, int(proxy_port_s)), timeout=timeout)
    s.settimeout(timeout)
    s.sendall(b"\x05\x01\x00")
    resp = s.recv(2)
    if resp != b"\x05\x00":
        raise RuntimeError(f"SOCKS auth failed: {resp!r}")
    host_b = host.encode("idna")
    req = b"\x05\x01\x00\x03" + bytes([len(host_b)]) + host_b + struct.pack("!H", port)
    s.sendall(req)
    hdr = s.recv(4)
    if len(hdr) < 4 or hdr[1] != 0:
        raise RuntimeError(f"SOCKS connect failed: {hdr!r}")
    atyp = hdr[3]
    if atyp == 1:
        s.recv(6)
    elif atyp == 3:
        ln = s.recv(1)[0]
        s.recv(ln + 2)
    elif atyp == 4:
        s.recv(18)
    return s


def request(url: str, data: bytes | None = None, headers: dict | None = None, timeout: float = 40):
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    raw = socks_socket(host, port, timeout=timeout)
    if parsed.scheme == "https":
        ctx = ssl.create_default_context()
        sock = ctx.wrap_socket(raw, server_hostname=host)
    else:
        sock = raw
    hdrs = {
        "Host": host if (parsed.port in (None, 80, 443)) else f"{host}:{port}",
        "User-Agent": "Mozilla/5.0 (compatible; GovbotProbe/1.0)",
        "Accept": "*/*",
        "Connection": "close",
    }
    if headers:
        hdrs.update(headers)
    body = data or b""
    if data is not None:
        hdrs["Content-Length"] = str(len(body))
    method = "POST" if data is not None else "GET"
    req = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
    sock.sendall(req.encode("ascii") + body)
    chunks = []
    while True:
        buf = sock.recv(65536)
        if not buf:
            break
        chunks.append(buf)
    sock.close()
    raw_resp = b"".join(chunks)
    head, _, rest = raw_resp.partition(b"\r\n\r\n")
    status_line = head.split(b"\r\n", 1)[0].decode("latin1", "replace")
    status = int(status_line.split()[1])
    # handle chunked
    header_text = head.decode("latin1", "replace").lower()
    if "transfer-encoding: chunked" in header_text:
        rest = dechunk(rest)
    return status, rest


def dechunk(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        j = data.find(b"\r\n", i)
        if j < 0:
            break
        size = int(data[i:j].split(b";", 1)[0], 16)
        if size == 0:
            break
        i = j + 2
        out.extend(data[i : i + size])
        i += size + 2
    return bytes(out)


def main() -> int:
    print("socks", SOCKS or "direct")
    status, body = request(FRONTEND)
    print("frontend", status, len(body))
    html = body.decode("utf-8", "replace")
    print(html[:800])
    scripts = re.findall(r'src=["\']([^"\']*main\.[^"\']+\.js)["\']', html)
    print("main scripts", scripts)
    status, env = request(urllib.parse.urljoin(FRONTEND, "env.js"))
    print("env.js", status, env.decode("utf-8", "replace")[:500])
    main_url = urllib.parse.urljoin(FRONTEND, scripts[0])
    status, js_b = request(main_url)
    print("main.js", status, len(js_b))
    js = js_b.decode("utf-8", "replace")
    token_m = re.search(r'getToken=function\(\)\{return"token=([^"]+)"\}', js)
    print("token found", bool(token_m), "len", len(token_m.group(1)) if token_m else 0)
    print("RouterModule", "RouterModule" in js, "redirectTo", "redirectTo" in js)
    print("paths", sorted(set(re.findall(r'path:"([^"]*)"', js)))[:40])
    for needle in ["app-case-details", "navigateToBase", "selectedRecno", "/case", "case/"]:
        print(needle, js.count(needle))
    # quoted route-like
    strs = sorted(set(re.findall(r'["\'](/?[A-Za-z][A-Za-z0-9_\-/:]{1,40})["\']', js)))
    print("interesting strings:")
    for s in strs:
        if any(k in s.lower() for k in ["case", "doc", "search", "detail", "home", "receipt"]):
            print(" ", s)

    token = token_m.group(1)
    q = urllib.parse.urlencode({"token": token})
    today = date.today()
    from_d = today - timedelta(days=10)
    payload = {
        "CaseType": 100004,
        "FromDate": f"{from_d.year}/{from_d.month}/{from_d.day}",
        "ToDate": f"{today.year}/{today.month}/{today.day}",
    }
    status, body = request(
        API + "case?" + q,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    print("POST case", status, len(body))
    cases = json.loads(body)
    print("n_cases", len(cases))
    print("keys", sorted(cases[0].keys()))
    print("first", json.dumps(cases[0], ensure_ascii=False)[:1500])
    recno = cases[0]["Recno"]
    status, body = request(API + f"case/{recno}?" + q, headers={"Accept": "application/json"})
    print("GET case", status, len(body))
    detail = json.loads(body)
    print("detail keys", sorted(detail.keys()) if isinstance(detail, dict) else type(detail))
    print("CaseDocuments", json.dumps(detail.get("CaseDocuments"), ensure_ascii=False)[:800] if isinstance(detail, dict) else None)

    # candidate deep links: fetch HTML only, SPA will still return index
    for path in [f"case/{recno}", f"cases/{recno}", f"#/case/{recno}", f"?recno={recno}"]:
        url = urllib.parse.urljoin(FRONTEND, path)
        try:
            st, b = request(url, timeout=25)
            print("deeplink", st, url, "bytes", len(b), b[:80])
        except Exception as e:
            print("deeplink fail", url, e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
