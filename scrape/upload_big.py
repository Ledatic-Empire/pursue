#!/usr/bin/env python3
"""upload_big.py — push >100MiB files to R2 via the worker's multipart endpoints.

Splits the file locally into 50 MiB parts, uploads each via the
`/admin/pursue-mp-part` route, then calls `/admin/pursue-mp-complete`.
"""
import json
import os
import sys
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path

ORIGIN = "https://ledatic.org"
PART_SIZE = 50 * 1024 * 1024  # 50 MiB — well under CF edge body cap


UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15"


def http(method, url, *, body=None, headers=None):
    headers = dict(headers or {})
    headers.setdefault("User-Agent", UA)
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def main():
    if len(sys.argv) < 3:
        print("usage: upload_big.py <local_path> <r2_key>  (key like pursue/files/...)", file=sys.stderr)
        sys.exit(2)
    local = Path(sys.argv[1]).expanduser().resolve()
    key = sys.argv[2]
    if not local.exists():
        print(f"missing: {local}", file=sys.stderr); sys.exit(1)

    beacon_path = Path.home() / ".ledatic" / "entropy" / "beacon_token"
    token = beacon_path.read_text().strip()
    headers_auth = {"x-beacon-token": token}

    size = local.stat().st_size
    print(f"file: {local}  ({size:,} bytes)")
    print(f"r2 key: {key}")
    # Key goes into query strings; spaces and other reserved chars must
    # be percent-encoded or urllib.request rejects the URL as malformed.
    key_q = urllib.parse.quote(key, safe="/")

    # 1) init
    print("init multipart…")
    s, t = http("POST", f"{ORIGIN}/admin/pursue-mp-init?key={key_q}",
                headers={**headers_auth, "x-target-content-type": "application/pdf"})
    if s != 200:
        print(f"init failed: {s} {t}", file=sys.stderr); sys.exit(3)
    init = json.loads(t)
    upload_id = init["uploadId"]
    print(f"  uploadId={upload_id}")

    # 2) parts
    parts = []
    with local.open("rb") as f:
        partnum = 0
        while True:
            chunk = f.read(PART_SIZE)
            if not chunk:
                break
            partnum += 1
            print(f"part {partnum}  ({len(chunk):,} bytes)…", end="", flush=True)
            s, t = http(
                "PUT",
                f"{ORIGIN}/admin/pursue-mp-part?key={key_q}&uploadId={upload_id}&part={partnum}",
                body=chunk,
                headers={**headers_auth, "Content-Type": "application/octet-stream"},
            )
            if s != 200:
                print(f" FAIL {s} {t}", file=sys.stderr); sys.exit(4)
            j = json.loads(t)
            parts.append({"partNumber": partnum, "etag": j["etag"]})
            print(f" etag={j['etag'][:12]}…")

    # 3) complete
    print("complete…")
    body = json.dumps({"parts": parts}).encode()
    s, t = http(
        "POST",
        f"{ORIGIN}/admin/pursue-mp-complete?key={key_q}&uploadId={upload_id}",
        body=body,
        headers={**headers_auth, "Content-Type": "application/json"},
    )
    if s != 200:
        print(f"complete failed: {s} {t}", file=sys.stderr); sys.exit(5)
    print(f"  done: {t}")


if __name__ == "__main__":
    main()
