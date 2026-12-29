#!/usr/bin/env python3
"""Collect new Granskningsnämnden cases from Mediemyndighetens webbdiarium."""

from __future__ import annotations

import json
import os
import re
import socket
import ssl
import struct
import sys
import tempfile
import urllib.parse
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

STOCKHOLM = ZoneInfo("Europe/Stockholm")
FRONTEND_URLS = (
    "https://webbdiarium.mprt.se/",
    "https://webbdiarium.mediemyndigheten.se/",
)
DEFAULT_API = "https://webbdiarium.mediemyndigheten.se:8443/api/"
CASE_TYPE_GRANSKNING = 100004
LOOKBACK_DAYS = 10
CASE_FIELDS = (
    "Recno",
    "CaseNumber",
    "Title",
    "StartDate",
    "CaseType",
    "CaseStatus",
    "Kvittonummer",
    "Beslutsdatum",
    "Beslutstyp",
    "Program",
    "Sandningstid",
    "ProgramExtContact",
    "Notes",
    "CF_bedomning",
    "CaseDocuments",
)
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SEEN_PATH = DATA_DIR / "seen.json"
LATEST_PATH = DATA_DIR / "latest.json"
FILES_DIR = DATA_DIR / "files"
USER_AGENT = "Mozilla/5.0 (compatible; GovbotCollector/1.0)"
TOKEN_RE = re.compile(r'getToken=function\(\)\{return"token=([^"]+)"\}')
MAIN_JS_RE = re.compile(r'src=["\']([^"\']*main\.[^"\']+\.js)["\']')
API_URL_RE = re.compile(r"window\.__env\.apiUrl\s*=\s*'([^']+)'")


class CollectorError(RuntimeError):
    pass


def log(message: str) -> None:
    print(message, flush=True)


def stockholm_now() -> datetime:
    return datetime.now(STOCKHOLM)


def format_api_date(value: date) -> str:
    return f"{value.year}/{value.month}/{value.day}"


def parse_start_date(value: object) -> date | None:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19] if "T" in text else text[:10], fmt).date()
        except ValueError:
            continue
    return None


def socks_connect(host: str, port: int, timeout: float) -> socket.socket:
    socks = os.environ.get("DIARY_SOCKS", "").strip()
    if not socks:
        last_error: Exception | None = None
        try:
            infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise CollectorError(f"DNS lookup failed for {host}: {exc}") from exc
        for family, socktype, proto, _canon, addr in infos:
            sock = socket.socket(family, socktype, proto)
            sock.settimeout(timeout)
            try:
                sock.connect(addr)
                return sock
            except OSError as exc:
                last_error = exc
                sock.close()
        raise CollectorError(f"Could not connect to {host}:{port}: {last_error}")

    proxy_host, proxy_port_s = socks.rsplit(":", 1)
    sock = socket.create_connection((proxy_host, int(proxy_port_s)), timeout=timeout)
    sock.settimeout(timeout)
    sock.sendall(b"\x05\x01\x00")
    hello = sock.recv(2)
    if hello != b"\x05\x00":
        sock.close()
        raise CollectorError(f"SOCKS handshake failed: {hello!r}")
    host_b = host.encode("idna")
    sock.sendall(b"\x05\x01\x00\x03" + bytes([len(host_b)]) + host_b + struct.pack("!H", port))
    header = _recv_exact(sock, 4)
    if header[1] != 0:
        sock.close()
        raise CollectorError(f"SOCKS connect to {host}:{port} failed with code {header[1]}")
    atyp = header[3]
    if atyp == 1:
        _recv_exact(sock, 6)
    elif atyp == 3:
        length = _recv_exact(sock, 1)[0]
        _recv_exact(sock, length + 2)
    elif atyp == 4:
        _recv_exact(sock, 18)
    else:
        sock.close()
        raise CollectorError(f"SOCKS returned unknown address type {atyp}")
    return sock


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise CollectorError("Connection closed while reading SOCKS reply")
        buf.extend(chunk)
    return bytes(buf)


def dechunk(data: bytes) -> bytes:
    out = bytearray()
    index = 0
    while index < len(data):
        line_end = data.find(b"\r\n", index)
        if line_end < 0:
            break
        size = int(data[index:line_end].split(b";", 1)[0], 16)
        if size == 0:
            break
        start = line_end + 2
        out.extend(data[start : start + size])
        index = start + size + 2
    return bytes(out)


def http_request(
    url: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 45,
) -> tuple[int, dict[str, str], bytes]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise CollectorError(f"Unsupported URL: {url}")
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    raw = socks_connect(host, port, timeout)
    sock: socket.socket
    if parsed.scheme == "https":
        context = ssl.create_default_context()
        sock = context.wrap_socket(raw, server_hostname=host)
    else:
        sock = raw
    sock.settimeout(timeout)

    request_headers = {
        "Host": host if parsed.port in (None, 80, 443) else f"{host}:{port}",
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Connection": "close",
    }
    if headers:
        request_headers.update(headers)
    body = data or b""
    if data is not None:
        request_headers["Content-Length"] = str(len(body))
    method = "POST" if data is not None else "GET"
    payload = (
        f"{method} {path} HTTP/1.1\r\n"
        + "".join(f"{key}: {value}\r\n" for key, value in request_headers.items())
        + "\r\n"
    ).encode("ascii") + body

    try:
        sock.sendall(payload)
        chunks: list[bytes] = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        sock.close()

    raw_response = b"".join(chunks)
    if b"\r\n\r\n" not in raw_response:
        raise CollectorError(f"Malformed HTTP response from {url}")
    head, _, rest = raw_response.partition(b"\r\n\r\n")
    header_lines = head.decode("latin1", "replace").split("\r\n")
    status_parts = header_lines[0].split()
    if len(status_parts) < 2 or not status_parts[1].isdigit():
        raise CollectorError(f"Bad status line from {url}: {header_lines[0]}")
    status = int(status_parts[1])
    response_headers: dict[str, str] = {}
    for line in header_lines[1:]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        response_headers[key.strip().lower()] = value.strip()
    if response_headers.get("transfer-encoding", "").lower() == "chunked":
        rest = dechunk(rest)
    return status, response_headers, rest


def http_get(url: str, timeout: float = 45) -> bytes:
    status, _headers, body = http_request(url, timeout=timeout)
    if status != 200:
        raise CollectorError(f"GET {url} failed with HTTP {status}: {body[:300]!r}")
    return body


def http_get_json(url: str) -> object:
    body = http_get(url)
    try:
        return json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise CollectorError(f"Invalid JSON from {url}: {exc}") from exc


def http_post_json(url: str, payload: dict) -> object:
    status, _headers, body = http_request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    if status != 200:
        raise CollectorError(f"POST {url} failed with HTTP {status}: {body[:300]!r}")
    try:
        return json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise CollectorError(f"Invalid JSON from {url}: {exc}") from exc


def discover_frontend() -> tuple[str, str]:
    errors: list[str] = []
    for base in FRONTEND_URLS:
        try:
            html = http_get(base).decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - collect and try the next host
            errors.append(f"{base}: {exc}")
            continue
        match = MAIN_JS_RE.search(html)
        if not match:
            errors.append(f"{base}: main.<hash>.js not found")
            continue
        return base, urllib.parse.urljoin(base, match.group(1))
    raise CollectorError("Could not load the diary frontend: " + " | ".join(errors))


def discover_api_base(frontend: str) -> str:
    try:
        env_js = http_get(urllib.parse.urljoin(frontend, "env.js")).decode("utf-8", "replace")
    except CollectorError:
        return DEFAULT_API
    api = None
    for line in env_js.splitlines():
        stripped = line.strip()
        if stripped.startswith("//"):
            continue
        match = API_URL_RE.search(stripped)
        if match:
            api = match.group(1)
    if not api or not api.startswith("https://"):
        return DEFAULT_API
    if not api.endswith("/"):
        api += "/"
    return api


def fetch_token(main_js_url: str) -> str:
    js = http_get(main_js_url).decode("utf-8", "replace")
    match = TOKEN_RE.search(js)
    if not match:
        raise CollectorError(f"Anonymous token not found in {main_js_url}")
    return match.group(1)


def with_token(url: str, token: str) -> str:
    return url + ("&" if "?" in url else "?") + urllib.parse.urlencode({"token": token})


def load_seen() -> tuple[set[str], bool]:
    if not SEEN_PATH.exists():
        return set(), True
    try:
        payload = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CollectorError(f"Could not parse {SEEN_PATH}: {exc}") from exc
    if isinstance(payload, list):
        numbers = payload
    elif isinstance(payload, dict) and isinstance(payload.get("case_numbers"), list):
        numbers = payload["case_numbers"]
    else:
        raise CollectorError(f"Unexpected format in {SEEN_PATH}")
    return {str(item) for item in numbers}, False


def atomic_write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def case_record(raw: dict) -> dict:
    record = {field: raw.get(field) for field in CASE_FIELDS}
    return record


def document_recno(document: object) -> str | None:
    if not isinstance(document, dict):
        return None
    for key in ("Recno", "DocumentRecno", "recno"):
        if document.get(key) not in (None, ""):
            return str(document[key])
    return None


def document_title(document: dict) -> str | None:
    for key in ("Title", "DocumentTitle", "Name", "Rubrik"):
        value = document.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return cleaned or "file"


def enrich_documents(case: dict, api_base: str, token: str) -> None:
    documents = case.get("CaseDocuments") or []
    if not documents:
        case["documents"] = []
        return
    if not isinstance(documents, list):
        raise CollectorError(f"Unexpected CaseDocuments for {case.get('CaseNumber')}")

    enriched = []
    for document in documents:
        item: dict = {}
        if isinstance(document, dict):
            title = document_title(document)
            if title:
                item["title"] = title
            recno = document_recno(document)
            if recno:
                item["recno"] = recno
                detail = http_get_json(with_token(f"{api_base}document/{recno}", token))
                if isinstance(detail, dict):
                    detail_title = document_title(detail)
                    if detail_title:
                        item["title"] = detail_title
                    files = detail.get("Files") or []
                    stored_files = []
                    if isinstance(files, list):
                        for file_info in files:
                            stored_files.append(
                                maybe_download_file(case, file_info, api_base, token)
                            )
                    item["files"] = stored_files
        enriched.append(item)
    case["documents"] = enriched
    titles = [entry["title"] for entry in enriched if entry.get("title")]
    if titles:
        case["document_titles"] = titles


def maybe_download_file(case: dict, file_info: object, api_base: str, token: str) -> dict:
    if not isinstance(file_info, dict):
        return {"raw": file_info}
    info = {
        "filename": file_info.get("FileName") or file_info.get("Name") or file_info.get("Title"),
        "is_file_download": bool(file_info.get("IsFileDownload")),
    }
    encoded = file_info.get("FileEncodedRecno")
    if not info["is_file_download"] or not encoded:
        return info
    download_url = with_token(
        f"{api_base}file/download?{urllib.parse.urlencode({'id': encoded})}",
        token,
    )
    status, headers, body = http_request(download_url)
    if status != 200:
        raise CollectorError(
            f"File download failed for case {case.get('CaseNumber')} HTTP {status}"
        )
    filename = info["filename"] or f"{encoded}.bin"
    disposition = headers.get("content-disposition", "")
    match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', disposition, re.I)
    if match:
        filename = urllib.parse.unquote(match.group(1))
    case_dir = FILES_DIR / safe_name(str(case.get("CaseNumber") or case.get("Recno")))
    case_dir.mkdir(parents=True, exist_ok=True)
    target = case_dir / safe_name(str(filename))
    target.write_bytes(body)
    info["stored_as"] = str(target.relative_to(ROOT))
    return info


def collect() -> int:
    now = stockholm_now()
    today = now.date()
    from_date = today - timedelta(days=LOOKBACK_DAYS)
    yesterday = today - timedelta(days=1)

    frontend, main_js_url = discover_frontend()
    api_base = discover_api_base(frontend)
    token = fetch_token(main_js_url)
    log(f"Frontend {frontend}")
    log(f"API {api_base}")
    log(f"Token length {len(token)}")

    payload = {
        "CaseType": CASE_TYPE_GRANSKNING,
        "FromDate": format_api_date(from_date),
        "ToDate": format_api_date(today),
    }
    cases = http_post_json(with_token(api_base + "case", token), payload)
    if not isinstance(cases, list):
        raise CollectorError(f"Case search did not return a list: {type(cases).__name__}")
    log(f"Fetched {len(cases)} cases from {payload['FromDate']} to {payload['ToDate']}")

    seen, first_run = load_seen()
    fetched_numbers: list[str] = []
    new_cases: list[dict] = []

    for raw in cases:
        if not isinstance(raw, dict):
            raise CollectorError("Case list contained a non-object item")
        case_number = raw.get("CaseNumber")
        recno = raw.get("Recno")
        if not case_number or recno in (None, ""):
            raise CollectorError(f"Case missing CaseNumber or Recno: {raw!r}")
        case_number = str(case_number)
        fetched_numbers.append(case_number)
        if case_number in seen:
            continue

        start = parse_start_date(raw.get("StartDate"))
        if first_run and (start is None or start < yesterday):
            continue

        detail = http_get_json(with_token(f"{api_base}case/{recno}", token))
        if not isinstance(detail, dict):
            raise CollectorError(f"Case detail for {case_number} was not an object")
        record = case_record(detail)
        enrich_documents(record, api_base, token)
        new_cases.append(record)

    latest = {
        "generated_at": now.isoformat(timespec="seconds"),
        "new_cases": new_cases,
    }
    updated_seen = sorted(seen.union(fetched_numbers))

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_json(LATEST_PATH, latest)
    atomic_write_json(SEEN_PATH, {"case_numbers": updated_seen})
    log(f"Wrote {LATEST_PATH} with {len(new_cases)} new cases")
    log(f"Wrote {SEEN_PATH} with {len(updated_seen)} case numbers")
    if first_run:
        log("First run: reported only cases registered today and yesterday")
    return 0


def main() -> int:
    try:
        return collect()
    except Exception as exc:  # noqa: BLE001 - fail loudly for Actions
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
