#!/usr/bin/env python3
"""batch_fetch.py — drive Safari to mirror the war.gov UAP archive
through the local HTTPS relay.

Workflow per record:
  1. Page-side: fetch PDF from war.gov (authenticated session, only path
     that gets past Akamai), then POST the bytes to https://localhost:8767/put.
  2. Relay-side: stream bytes to disk, sha256 on the way, return JSON
     with {ok, name, size, sha256}.
  3. CLI-side: read the relay's response from window.__r, append a
     pursue-style manifest line to scrape/raw_manifest.jsonl.

Pre-conditions:
  * Safari open with https://www.war.gov/UFO/ as the front tab
  * scrape/relay.py running on https://localhost:8767/
  * cert trusted in login keychain so Safari accepts cross-origin fetches
"""

import csv
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "scrape" / "uap-csv.csv"
FILES_DIR = ROOT / "files"
RAW_MANIFEST = ROOT / "scrape" / "raw_manifest.jsonl"
RELAY = "https://localhost:8767"


def safe_name(name: str) -> str:
    name = name.strip().lower()
    name = re.sub(r"[^a-z0-9._-]+", "_", name)
    return name or "unnamed"


def osascript_run(js: str, timeout: int = 60) -> str:
    js_escaped = js.replace("\\", "\\\\").replace('"', '\\"')
    cmd = [
        "osascript",
        "-e",
        f'tell application "Safari" to do JavaScript "{js_escaped}" in current tab of front window',
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"osascript failed: {r.stderr.strip()}")
    return r.stdout.rstrip("\n")


def safari_fetch_to_relay(url: str, name: str, max_seconds: int = 600) -> dict:
    """Tell Safari to fetch `url` then POST to the relay under `name`."""
    js = (
        "(async () => { try { "
        "window.__r = ''; "
        f"const r = await fetch({json.dumps(url)}, {{credentials:'include'}}); "
        "if (!r.ok) { window.__r = JSON.stringify({error:'http '+r.status}); return; } "
        "const buf = await r.arrayBuffer(); "
        f"const u = await fetch({json.dumps(RELAY + '/put?name=' + name)}, "
        "{method:'POST', body: buf}); "
        "if (!u.ok) { window.__r = JSON.stringify({error:'relay '+u.status}); return; } "
        "window.__r = await u.text(); "
        "} catch (e) { window.__r = JSON.stringify({error: 'ERR ' + (e.message||e)}); } })()"
    )
    osascript_run(js)
    deadline = time.time() + max_seconds
    while time.time() < deadline:
        status = osascript_run('window.__r || ""').strip()
        if status:
            try:
                return json.loads(status)
            except Exception:  # noqa: BLE001
                return {"error": f"bad json: {status[:200]}"}
        time.sleep(1.0)
    return {"error": "timeout"}


def parse_csv_rows(path: Path):
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            row = {k: (v or "").strip() for k, v in row.items() if k}
            row["Title"] = row.get("Title", "").replace("\n", " ").strip()
            yield row


def already_done(rec_path: Path, url: str) -> bool:
    if not rec_path.exists():
        return False
    needle = f'"url": {json.dumps(url)}'
    with rec_path.open("r", encoding="utf-8") as f:
        for line in f:
            if needle in line:
                rec = json.loads(line)
                if rec.get("status") == "downloaded":
                    return True
    return False


def write_record(line: dict) -> None:
    with RAW_MANIFEST.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def main():
    if not CSV_PATH.exists():
        print(f"missing CSV: {CSV_PATH}", file=sys.stderr)
        sys.exit(1)
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    RAW_MANIFEST.parent.mkdir(parents=True, exist_ok=True)

    rows = list(parse_csv_rows(CSV_PATH))
    # Pull every row that has a war.gov-hosted asset link.  CSV "Type"
    # is one of {PDF, IMG, VID}; PDFs and IMGs both live at the link in
    # column "PDF | Image Link".  VID rows point at DVIDS and need a
    # separate fetch path — skip them here.
    asset_rows = [r for r in rows
                  if r.get("Type", "").upper() in ("PDF", "IMG")
                  and r.get("PDF | Image Link")]
    uniq_urls = []
    seen = set()
    for r in asset_rows:
        u = r["PDF | Image Link"].strip()
        if u and u not in seen:
            uniq_urls.append(r)
            seen.add(u)
    print(f"manifest rows: {len(rows)} total, {len(asset_rows)} with assets, {len(uniq_urls)} unique URLs")

    for idx, row in enumerate(uniq_urls, 1):
        pdf_url = row["PDF | Image Link"].strip()
        thumb_url = row.get("Modal Image", "").strip()
        title = row.get("Title", "")
        agency = row.get("Agency", "").strip() or "UNKNOWN"
        release_date = row.get("Release Date", "").strip()
        incident_date = row.get("Incident Date", "").strip()
        incident_location = row.get("Incident Location", "").strip()
        description = row.get("Description Blurb", "").strip()

        pdf_name = safe_name(os.path.basename(pdf_url))
        agency_dir = FILES_DIR / agency.lower()
        local_pdf_rel = agency.lower() + "/" + pdf_name

        if already_done(RAW_MANIFEST, pdf_url):
            print(f"[{idx}/{len(uniq_urls)}] skip done: {pdf_name}")
            continue

        print(f"[{idx}/{len(uniq_urls)}] {agency} {pdf_name}")
        agency_dir.mkdir(parents=True, exist_ok=True)
        # Relay writes to FILES_DIR/<name>; pass the agency-prefixed path so it
        # ends up at FILES_DIR/<agency>/<basename>.  But our relay's safe()
        # strips slashes — so we need to either pass a flat name and move it,
        # or extend the relay to honour subdirs.  Pass the flat name and move.
        t0 = time.time()
        resp = safari_fetch_to_relay(pdf_url, pdf_name)
        dt = time.time() - t0
        if "error" in resp:
            print(f"   FAIL ({dt:.1f}s): {resp['error']}")
            write_record({
                "url": pdf_url, "status": "failed", "last_error": resp["error"],
                "agency": agency, "title": title,
            })
            continue
        digest = resp.get("sha256", "")
        size = resp.get("size", 0)
        # Move from flat FILES_DIR/<name> into agency subdir.
        flat_path = FILES_DIR / pdf_name
        target_path = agency_dir / pdf_name
        if flat_path.exists() and flat_path != target_path:
            os.replace(flat_path, target_path)
        print(f"   PDF   {size/1024/1024:.2f} MB  sha256 {digest[:16]}…  {dt:.1f}s")

        thumb_digest = ""
        thumb_size = 0
        thumb_local_rel = ""
        if thumb_url:
            thumb_name = safe_name(os.path.basename(thumb_url))
            # Namespace under <agency>/thumbnail/ so primary and thumbnail
            # never collide on a shared basename. Standalone-image records
            # (e.g. NASA UAP photos) have the same basename for both URLs;
            # before this, the thumbnail download silently overwrote the
            # primary on disk while the manifest still claimed the primary
            # sha — breaking byte-attestation. (Caught 2026-05-09.)
            relay_thumb = f"thumbnail.{thumb_name}"  # flat-dir alias
            tresp = safari_fetch_to_relay(thumb_url, relay_thumb, max_seconds=120)
            if "error" not in tresp:
                thumb_digest = tresp.get("sha256", "")
                thumb_size = tresp.get("size", 0)
                flat_t = FILES_DIR / relay_thumb
                thumb_dir = agency_dir / "thumbnail"
                thumb_dir.mkdir(parents=True, exist_ok=True)
                target_t = thumb_dir / thumb_name
                if flat_t.exists():
                    os.replace(flat_t, target_t)
                thumb_local_rel = agency.lower() + "/thumbnail/" + thumb_name
                print(f"   thumb {thumb_size/1024:.0f} KB")
            else:
                print(f"   thumb fail: {tresp['error']}")
                thumb_url = ""

        # Detect file type from the URL extension; CSV "Type" is too
        # coarse (IMG covers png/jpg/etc).
        ext = pdf_url.rsplit(".", 1)[-1].lower() if "." in pdf_url else "bin"
        rec = {
            "url": pdf_url,
            "title": title,
            "agency": agency,
            "release_date": release_date,
            "incident_date": incident_date,
            "incident_location": incident_location,
            "description": description,
            "file_type": ext,
            "status": "downloaded",
            "local_path": "files/" + local_pdf_rel,
            "sha256": digest,
            "size_bytes": size,
            "thumbnail_url": thumb_url,
            "thumbnail_local": ("files/" + thumb_local_rel) if thumb_local_rel else "",
            "thumbnail_sha256": thumb_digest,
            "thumbnail_size_bytes": thumb_size,
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        write_record(rec)


if __name__ == "__main__":
    main()
