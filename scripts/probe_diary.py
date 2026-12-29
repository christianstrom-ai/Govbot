#!/usr/bin/env python3
"""One-shot probe of the public webbdiarium frontend and API. Not used in production."""

from __future__ import annotations

import json
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

FRONTEND = "https://webbdiarium.mprt.se/"
API = "https://webbdiarium.mediemyndigheten.se:8443/api/"
UA = "Mozilla/5.0 (compatible; GovbotProbe/1.0)"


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
        return None, {}, str(e).encode(), url


def main() -> int:
    print("=== frontend ===")
    status, headers, body, final = fetch(FRONTEND)
    print("status", status, "final", final, "len", len(body) if isinstance(body, (bytes, bytearray)) else body)
    if status != 200:
        print(body[:500])
        return 1
    html = body.decode("utf-8", "replace")
    print(html[:2000])
    scripts = re.findall(r'src=["\']([^"\']*main\.[^"\']+\.js)["\']', html)
    print("main scripts", scripts)
    if not scripts:
        scripts = re.findall(r'src=["\']([^"\']+\.js)["\']', html)
        print("all scripts", scripts)
    if not scripts:
        return 1
    main_src = scripts[0]
    main_url = urllib.parse.urljoin(FRONTEND, main_src)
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

    # Angular routes and case-related strings
    paths = sorted(set(re.findall(r'path:"([^"]*)"', js)))
    print("router paths:", paths)
    for pat in [
        r'.{0,80}case.{0,80}',
        r'.{0,60}Recno.{0,60}',
        r'.{0,60}casedetail.{0,60}',
        r'.{0,60}CaseNumber.{0,60}',
        r'routerLink[^,]{0,80}',
        r'navigate\([^)]{0,80}\)',
    ]:
        hits = re.findall(pat, js, flags=re.I)
        print(f"--- hits for {pat!r}: {len(hits)} ---")
        for h in hits[:25]:
            print(h.replace("\n", " ")[:200])

    # Also dump nearby getToken
    idx = js.find("getToken")
    print("getToken context:", js[max(0, idx - 40) : idx + 120] if idx >= 0 else "missing")

    if not token_m:
        return 1
    token = token_m.group(1)
    q = urllib.parse.urlencode({"token": token})

    today = date.today()
    from_d = today - timedelta(days=10)
    payload = {
        "CaseType": 100004,
        "FromDate": f"{from_d.year}/{from_d.month}/{from_d.day}",
        "ToDate": f"{today.year}/{today.month}/{today.day}",
    }
    print("=== POST case ===", payload)
    status, headers, body, final = fetch(
        API + "case?" + q,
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
    print("first case", json.dumps(cases[0], ensure_ascii=False)[:2000])
    recno = cases[0].get("Recno")
    print("=== GET case/Recno ===", recno)
    status, headers, body, final = fetch(API + f"case/{recno}?" + q, headers={"Accept": "application/json"})
    print("status", status, "len", len(body))
    detail = json.loads(body) if status == 200 else None
    if detail:
        print("detail keys", sorted(detail.keys()) if isinstance(detail, dict) else type(detail))
        print(json.dumps(detail, ensure_ascii=False)[:3000])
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
                    API + f"document/{doc_recno}?" + q, headers={"Accept": "application/json"}
                )
                print("document status", status, body[:1500])

    # Candidate deep links
    case_number = cases[0].get("CaseNumber", "")
    encoded_cn = urllib.parse.quote(str(case_number), safe="")
    candidates = [
        f"https://webbdiarium.mprt.se/case/{recno}",
        f"https://webbdiarium.mprt.se/cases/{recno}",
        f"https://webbdiarium.mprt.se/#/case/{recno}",
        f"https://webbdiarium.mprt.se/casedetail/{recno}",
        f"https://webbdiarium.mprt.se/case/{encoded_cn}",
        f"https://webbdiarium.mediemyndigheten.se/case/{recno}",
        f"https://webbdiarium.mprt.se/?case={recno}",
        f"https://webbdiarium.mprt.se/details/{recno}",
        f"https://webbdiarium.mprt.se/arende/{recno}",
    ]
    # Add any router path that looks like a case detail
    for p in paths:
        if re.search(r"case|arende|detail|recno", p, re.I):
            filled = p.replace(":id", str(recno)).replace(":recno", str(recno)).replace(":Recno", str(recno))
            filled = re.sub(r":[A-Za-z]+", str(recno), filled)
            candidates.append(urllib.parse.urljoin(FRONTEND, filled.lstrip("/")))

    print("=== candidate urls ===")
    seen = set()
    for url in candidates:
        if url in seen:
            continue
        seen.add(url)
        status, headers, body, final = fetch(url, timeout=30)
        snippet = body[:200].decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else str(body)[:200]
        print(status, url, "->", final, "len", len(body) if isinstance(body, (bytes, bytearray)) else 0, "snip", snippet.replace("\n", " ")[:120])

    # Search JS for URL construction
    for m in re.finditer(r'["\'](/[^"\']*(?:case|Case|detail|Detail)[^"\']*)["\']', js):
        print("js path literal", m.group(1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
