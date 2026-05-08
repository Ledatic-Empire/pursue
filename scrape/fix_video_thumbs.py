#!/usr/bin/env python3
"""fix_video_thumbs.py — rewrite VID record thumbnails with unique
filenames per video.  DVIDS hosts every thumbnail at the same basename
(`2000w_q95.jpg`), so my first pass collapsed all 28 thumbs into one
file.  This script:

  * walks raw_manifest.jsonl for records with file_type=mp4
  * re-fetches the DVIDS thumbnail
  * saves it as <dvids_id>.jpg next to the mp4
  * rewrites the record's thumbnail fields in place

mp4 bytes are untouched.  The shared shoddy thumb is left on disk;
attest_and_upload will simply not reference it.
"""
import hashlib
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "scrape" / "raw_manifest.jsonl"
FILES = ROOT / "files"

DVIDS_API = "https://api.dvidshub.net/asset"
DVIDS_KEY = "key-68bb60d16b35e"
HEADERS_API = {
    "User-Agent": "Mozilla/5.0 Safari/605.1.15",
    "Referer": "https://www.war.gov/UFO/",
}
HEADERS_DL = {
    "User-Agent": HEADERS_API["User-Agent"],
    "Referer": "https://www.dvidshub.net/",
}


def get_thumb_url(vid: str) -> str | None:
    qs = urllib.parse.urlencode({"id": f"video:{vid}", "api_key": DVIDS_KEY})
    req = urllib.request.Request(f"{DVIDS_API}?{qs}", headers=HEADERS_API)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            j = json.load(r)
    except Exception as e:  # noqa: BLE001
        print(f"  api fail {vid}: {e}", file=sys.stderr); return None
    return (j.get("results") or {}).get("image")


def download(url: str, out: Path):
    out.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers=HEADERS_DL)
    h = hashlib.sha256(); n = 0
    with urllib.request.urlopen(req, timeout=120) as r, out.open("wb") as f:
        while True:
            chunk = r.read(1 << 15)
            if not chunk: break
            f.write(chunk); h.update(chunk); n += len(chunk)
    return n, h.hexdigest()


def main():
    lines = RAW.read_text().splitlines()
    out_lines = []
    fixed = 0
    for ln in lines:
        if not ln.strip():
            out_lines.append(ln); continue
        rec = json.loads(ln)
        if rec.get("file_type") != "mp4":
            out_lines.append(ln); continue
        vid = rec.get("dvids_id")
        if not vid:
            out_lines.append(ln); continue
        agency_dir = (FILES / Path(rec["local_path"]).parent.name).resolve()
        # Re-derive the agency dir from the mp4 path so spaces survive.
        local_pdf = ROOT / rec["local_path"]
        agency_dir = local_pdf.parent
        thumb_url = get_thumb_url(vid)
        if not thumb_url:
            out_lines.append(ln); continue
        thumb_local = agency_dir / f"video-{vid}.jpg"
        try:
            sz, dg = download(thumb_url, thumb_local)
        except Exception as e:  # noqa: BLE001
            print(f"  thumb fail {vid}: {e}", file=sys.stderr)
            out_lines.append(ln); continue
        rec["thumbnail_url"] = thumb_url
        rec["thumbnail_local"] = "files/" + str(thumb_local.relative_to(FILES)).replace(os.sep, "/")
        rec["thumbnail_sha256"] = dg
        rec["thumbnail_size_bytes"] = sz
        out_lines.append(json.dumps(rec, ensure_ascii=False))
        fixed += 1
        print(f"  {vid} → {thumb_local.name} ({sz:,} B)")
    RAW.write_text("\n".join(out_lines) + ("\n" if out_lines else ""))
    print(f"\nfixed {fixed} thumbnails")


if __name__ == "__main__":
    main()
