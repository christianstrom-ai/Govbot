#!/usr/bin/env python3
"""One-shot probe of the public webbdiarium frontend and API. Not used in production."""

from __future__ import annotations

import json
import re
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

FRONTEND_CANDIDATES = [
    "https://webbdiarium.mprt.se/",
    "https://webbdiarium.mediemyndigheten.se/",
]
API_CANDIDATES = [
    "https://webbdiarium.mediemyndigheten.se:8443/api/",
    "https://webbdiarium.mprt.se:8443/api/",
]
UA = "Mozilla/5.0 (compatible; GovbotProbe/1.0)"


def dns_report(host: str) -> None:
    print(f"--- DNS {host} ---")
    for family, label in ((socket.AF_INET, "A"), (socket.AF_INET6, "AAAA")):
        try:
            infos = socket.getaddrinfo(host, 443, family, socket.SOCK_STREAM)
            addrs = sorted({item[4][0] for item in infos})
            print(label, addrs)
        except Exception as e:
            print(label, type(e).__name__, e)


def force_ipv4() -> None:
    orig = socket.getaddrinfo

    def ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
        return orig(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = ipv4_only  # type: ignore[assignment]


def fetch(url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 60):
    hdrs = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data else "GET")
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, dict(resp.headers), body, resp.geturl()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read(), url
    except Exception as e:
        return None, {}, f"{type(e).__name__}: {e}".encode(), url


def curl(url: str) -> None:
    print(f"--- curl {url} ---")
    try:
        out = subprocess.run(
            ["curl", "-4", "-sS", "-D", "-", "-o", "/tmp/curl-body", "--max-time", "25", "-A", UA, url],
            capture_output=True,
            text=True,
            timeout=30,
        )
        print("exit", out.returncode)
        print(out.stdout[:800])
        print(out.stderr[:400])
        try:
            with open("/tmp/curl-body", "rb") as f:
                body = f.read(300)
            print("body", body[:300])
        except FileNotFoundError:
            pass
    except Exception as e:
        print("curl failed", e)


def main() -> int:
    print("=== diagnostics ===")
    for host in [
        "webbdiarium.mprt.se",
        "webbdiarium.mediemyndigheten.se",
        "github.com",
    ]:
        dns_report(host)
    for url in FRONTEND_CANDIDATES + API_CANDIDATES:
        curl(url)

    print("=== python default stack ===")
    for url in FRONTEND_CANDIDATES + API_CANDIDATES:
        status, headers, body, final = fetch(url, timeout=25)
        print(url, "status", status, "len", len(body), "err/body", body[:180])

    print("=== python forced IPv4 ===")
    force_ipv4()
    frontend_html = None
    frontend_base = None
    for url in FRONTEND_CANDIDATES:
        status, headers, body, final = fetch(url, timeout=30)
        print(url, "status", status, "final", final, "len", len(body) if isinstance(body, (bytes, bytearray)) else body)
        if status == 200 and isinstance(body, (bytes, bytearray)) and b"<" in body[:200]:
            frontend_html = body.decode("utf-8", "replace")
            frontend_base = final
            break
        print(body[:300])

    if not frontend_html:
        print("frontend unreachable even over IPv4")
        return 1

    print(frontend_html[:2000])
    scripts = re.findall(r'src=["\']([^"\']*main\.[^"\']+\.js)["\']', frontend_html)
    print("main scripts", scripts)
    if not scripts:
        scripts = re.findall(r'src=["\']([^"\']+\.js)["\']', frontend_html)
        print("all scripts", scripts)
    if not scripts:
        return 1
    main_url = urllib.parse.urljoin(frontend_base, scripts[0])
    print("=== main.js", main_url, "===")
    status, headers, body, final = fetch(main_url)
    print("status", status, "len", len(body))
    if status != 200:
        print(body[:500])
        return 1
    js = body.decode("utf-8", "replace")

    token_m = re.search(r'getToken=function\(\)\{return"token=([^"]+)"\}', js)
    if not token_m:
        token_m = re.search(r'getToken\s*=\s*function\s*\(\)\s*\{\s*return\s*"token=([^"]+)"', js)
    print("token found", bool(token_m), "len", len(token_m.group(1)) if token_m else 0)

    paths = sorted(set(re.findall(r'path:"([^"]*)"', js)))
    print("router paths:", paths)
    for pat in [
        r'.{0,80}case.{0,80}',
        r'.{0,60}Recno.{0,60}',
        r'.{0,60}casedetail.{0,60}',
        r'.{0,60}CaseNumber.{0,60}',
        r'navigate\([^)]{0,80}\)',
    ]:
        hits = re.findall(pat, js, flags=re.I)
        print(f"--- hits for {pat!r}: {len(hits)} ---")
        for h in hits[:30]:
            print(h.replace("\n", " ")[:220])

    idx = js.find("getToken")
    print("getToken context:", js[max(0, idx - 40) : idx + 120] if idx >= 0 else "missing")

    if not token_m:
        return 1
    token = token_m.group(1)
    q = urllib.parse.urlencode({"token": token})

    api = None
    for candidate in API_CANDIDATES:
        status, headers, body, final = fetch(candidate, timeout=25)
        print("API probe", candidate, status, body[:120])
        # even 404 means the host is reachable
        if status is not None:
            api = candidate
            break
    if not api:
        print("API unreachable")
        return 1

    today = date.today()
    from_d = today - timedelta(days=10)
    payload = {
        "CaseType": 100004,
        "FromDate": f"{from_d.year}/{from_d.month}/{from_d.day}",
        "ToDate": f"{today.year}/{today.month}/{today.day}",
    }
    print("=== POST case ===", payload, "api", api)
    status, headers, body, final = fetch(
        api + "case?" + q,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    print("status", status, "len", len(body), "ctype", headers.get("Content-Type"))
    if status != 200:
        print(body[:1000])
        return 1
    cases = json.loads(body)
    print("n_cases", len(cases) if isinstance(cases, list) else type(cases))
    if not isinstance(cases, list) or not cases:
        print(body[:1000])
        return 1
    print("first keys", sorted(cases[0].keys()))
    print("first case", json.dumps(cases[0], ensure_ascii=False)[:2500])
    recno = cases[0].get("Recno")
    print("=== GET case/Recno ===", recno)
    status, headers, body, final = fetch(api + f"case/{recno}?" + q, headers={"Accept": "application/json"})
    print("status", status, "len", len(body))
    detail = json.loads(body) if status == 200 else None
    if detail:
        print("detail keys", sorted(detail.keys()) if isinstance(detail, dict) else type(detail))
        print(json.dumps(detail, ensure_ascii=False)[:3500])
        docs = detail.get("CaseDocuments") if isinstance(detail, dict) else None
        print("CaseDocuments", json.dumps(docs, ensure_ascii=False)[:1500] if docs is not None else None)
        if docs:
            doc0 = docs[0] if isinstance(docs, list) else docs
            doc_recno = None
            if isinstance(doc0, dict):
                doc_recno = doc0.get("Recno") or doc0.get("DocumentRecno")
            print("doc0", doc0, "doc_recno", doc_recno)
            if doc_recno:
                status, headers, body, final = fetch(
                    api + f"document/{doc_recno}?" + q, headers={"Accept": "application/json"}
                )
                print("document status", status, body[:1500])

    case_number = cases[0].get("CaseNumber", "")
    encoded_cn = urllib.parse.quote(str(case_number), safe="")
    base = frontend_base or FRONTEND_CANDIDATES[0]
    candidates = [
        urllib.parse.urljoin(base, f"case/{recno}"),
        urllib.parse.urljoin(base, f"cases/{recno}"),
        urllib.parse.urljoin(base, f"#/case/{recno}"),
        urllib.parse.urljoin(base, f"casedetail/{recno}"),
        urllib.parse.urljoin(base, f"case/{encoded_cn}"),
        urllib.parse.urljoin(base, f"?case={recno}"),
        urllib.parse.urljoin(base, f"details/{recno}"),
        urllib.parse.urljoin(base, f"arende/{recno}"),
        urllib.parse.urljoin(base, f"casedetails/{recno}"),
        urllib.parse.urljoin(base, f"Case/{recno}"),
    ]
    for p in paths:
        if re.search(r"case|arende|detail|recno", p, re.I):
            filled = re.sub(r":[A-Za-z]+", str(recno), p)
            candidates.append(urllib.parse.urljoin(base, filled.lstrip("/")))

    print("=== candidate urls ===")
    seen = set()
    for url in candidates:
        if url in seen:
            continue
        seen.add(url)
        status, headers, body, final = fetch(url, timeout=30)
        snippet = body[:200].decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else str(body)[:200]
        print(status, url, "->", final, "len", len(body) if isinstance(body, (bytes, bytearray)) else 0, "snip", snippet.replace("\n", " ")[:120])

    for m in re.finditer(r'["\'](/[^"\']*(?:case|Case|detail|Detail)[^"\']*)["\']', js):
        print("js path literal", m.group(1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
