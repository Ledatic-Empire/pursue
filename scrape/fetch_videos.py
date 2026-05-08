#!/usr/bin/env python3
"""fetch_videos.py — pull the DVIDS-hosted videos out of the war.gov CSV.

The CSV has 28 rows of Type=VID with a `DVIDS Video ID` field but no
direct asset URL.  We hit the DVIDS public API (which the war.gov page
itself uses) to resolve each ID to a CloudFront mp4 URL, then download
and hash the bytes locally.

Unlike the PDFs/images, DVIDS doesn't go through Akamai — direct curl
works, no Safari relay needed.

Output: appends "downloaded" records to scrape/raw_manifest.jsonl with
file_type="mp4".  attest_and_upload.py picks them up on its next pass.
"""
import csv
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "scrape" / "uap-csv.csv"
RAW = ROOT / "scrape" / "raw_manifest.jsonl"
FILES_DIR = ROOT / "files"

DVIDS_API = "https://api.dvidshub.net/asset"
DVIDS_KEY = "key-68bb60d16b35e"   # the public key the war.gov page itself uses
DVIDS_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15",
    "Referer": "https://www.war.gov/UFO/",
}


def safe_name(name: str) -> str:
    name = name.strip().lower()
    return re.sub(r"[^a-z0-9._-]+", "_", name) or "unnamed"


def dvids_meta(video_id: str) -> dict | None:
    qs = urllib.parse.urlencode({"id": f"video:{video_id}", "api_key": DVIDS_KEY})
    url = f"{DVIDS_API}?{qs}"
    req = urllib.request.Request(url, headers=DVIDS_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            j = json.load(r)
    except Exception as e:  # noqa: BLE001
        print(f"  api fail {video_id}: {e}", file=sys.stderr)
        return None
    res = j.get("results")
    if not res:
        print(f"  no results for {video_id}: {j.get('errors')}", file=sys.stderr)
        return None
    return res


def pick_best_mp4(meta: dict) -> dict | None:
    """Prefer the largest mp4 — that's the canonical full-quality master.
    DVIDS lists multiple bitrate transcodes; we want the one without
    explicit dimensions in the filename (the master) or the highest size."""
    mp4s = [f for f in (meta.get("files") or []) if f.get("type") == "video/mp4" and f.get("src")]
    if not mp4s:
        return None
    # Sort by size desc; take the biggest as the canonical master.
    mp4s.sort(key=lambda f: f.get("size") or 0, reverse=True)
    return mp4s[0]


def parse_csv():
    return list(csv.DictReader(open(CSV_PATH, newline="", encoding="utf-8")))


def already(url: str) -> bool:
    if not RAW.exists():
        return False
    needle = json.dumps(url)
    for line in RAW.open():
        if needle in line:
            try:
                rec = json.loads(line)
                if rec.get("status") == "downloaded":
                    return True
            except Exception:
                pass
    return False


def write_record(rec: dict):
    with RAW.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def stream_download(url: str, out_path: Path) -> tuple[int, str] | None:
    """Stream-download `url` to disk + sha256 in one pass."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    h = hashlib.sha256()
    n = 0
    req = urllib.request.Request(url, headers={
        "User-Agent": DVIDS_HEADERS["User-Agent"],
        "Referer": "https://www.dvidshub.net/",
    })
    try:
        with urllib.request.urlopen(req, timeout=300) as r, tmp.open("wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                n += len(chunk)
    except Exception as e:  # noqa: BLE001
        print(f"  download fail: {e}", file=sys.stderr)
        if tmp.exists():
            tmp.unlink()
        return None
    os.replace(tmp, out_path)
    return n, h.hexdigest()


def main():
    rows = parse_csv()
    vid_rows = [r for r in rows if (r.get("Type", "").upper() == "VID")
                and (r.get("DVIDS Video ID") or "").strip()]
    print(f"VID rows: {len(vid_rows)}")
    seen_ids = set()
    todo = []
    for r in vid_rows:
        vid = (r.get("DVIDS Video ID") or "").strip()
        if vid and vid not in seen_ids:
            seen_ids.add(vid)
            todo.append((r, vid))
    print(f"unique video IDs: {len(todo)}")

    for i, (row, vid) in enumerate(todo, 1):
        title = (row.get("Title") or "").replace("\n", " ").strip()
        agency = (row.get("Agency") or "").strip() or "UNKNOWN"
        release_date = (row.get("Release Date") or "").strip()
        incident_date = (row.get("Incident Date") or "").strip()
        incident_location = (row.get("Incident Location") or "").strip()
        description = (row.get("Description Blurb") or "").strip()

        meta = dvids_meta(vid)
        if not meta:
            continue
        best = pick_best_mp4(meta)
        if not best:
            print(f"[{i}/{len(todo)}] no mp4 for {vid}")
            continue
        src = best["src"]
        size_hint = best.get("size") or 0

        if already(src):
            print(f"[{i}/{len(todo)}] skip done: {vid}")
            continue

        # Local layout mirrors the rest: files/<agency>/<basename>
        basename = safe_name(os.path.basename(urllib.parse.urlparse(src).path))
        agency_dir = FILES_DIR / agency.lower()
        local = agency_dir / basename

        print(f"[{i}/{len(todo)}] {agency} {title[:60]}")
        print(f"   src={src} ({size_hint:,} B expected)")
        t0 = time.time()
        result = stream_download(src, local)
        if result is None:
            write_record({"url": src, "status": "failed", "last_error": "download",
                          "agency": agency, "title": title, "dvids_id": vid})
            continue
        n, digest = result
        dt = time.time() - t0
        print(f"   wrote {local} ({n:,} B sha256 {digest[:16]}…) in {dt:.1f}s")

        thumb_url = (meta.get("image") or "").strip()
        thumb_local_rel = ""
        thumb_size = 0
        thumb_digest = ""
        if thumb_url:
            thumb_basename = safe_name(os.path.basename(urllib.parse.urlparse(thumb_url).path))
            tlocal = agency_dir / thumb_basename
            tres = stream_download(thumb_url, tlocal)
            if tres:
                thumb_size, thumb_digest = tres
                thumb_local_rel = f"{agency.lower()}/{thumb_basename}"
                print(f"   thumb {tlocal} ({thumb_size:,} B)")

        rec = {
            "url": src,
            "title": title,
            "agency": agency,
            "release_date": release_date,
            "incident_date": incident_date,
            "incident_location": incident_location,
            "description": description,
            "file_type": "mp4",
            "status": "downloaded",
            "local_path": "files/" + f"{agency.lower()}/{basename}",
            "sha256": digest,
            "size_bytes": n,
            "thumbnail_url": thumb_url,
            "thumbnail_local": ("files/" + thumb_local_rel) if thumb_local_rel else "",
            "thumbnail_sha256": thumb_digest,
            "thumbnail_size_bytes": thumb_size,
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "dvids_id": vid,
            "dvids_url": (meta.get("url") or ""),
            "duration_s": meta.get("duration") or 0,
        }
        write_record(rec)


if __name__ == "__main__":
    main()
