#!/usr/bin/env python3
"""attest_and_upload.py — finalize the mirror.

For every record in scrape/raw_manifest.jsonl whose status is
"downloaded":

  1. Run ~/projects/rail-https/tools/attest/attest.sh on the local PDF
     to bind sha256 + live entropy pulse + Ed25519 sig from fleet0.
  2. Optionally attest the thumbnail too (cheap, useful for proving
     the visual preview is unaltered).
  3. Upload PDF + thumbnail bytes to R2 via wrangler at
     `pursue/files/<rel_path>` keys.
  4. Build the final pursue/manifest.jsonl with the attestation block
     embedded per record.
  5. Upload the manifest to R2 at `pursue/manifest.jsonl`.

The page at ledatic.org/aliens reads `/pursue/manifest.jsonl` (served
by the worker from R2) and resolves every file URL through
`/pursue/files/<rel>`.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "scrape" / "raw_manifest.jsonl"
OUT_MANIFEST = ROOT / "scrape" / "pursue.jsonl"
ATTEST_SH = Path.home() / "projects" / "rail-https" / "tools" / "attest" / "attest.sh"
R2_BUCKET = "ledatic-reports"


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def attest_one(pdf: Path) -> dict | None:
    """Run attest.sh; return the parsed inner attestation or None on failure."""
    out_json = pdf.with_suffix(pdf.suffix + ".attestation.json")
    r = run([str(ATTEST_SH), str(pdf), str(out_json)])
    if r.returncode != 0:
        sys.stderr.write(f"  attest fail for {pdf.name}: {r.stderr.strip()[:200]}\n")
        return None
    try:
        return json.loads(out_json.read_text())
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"  attest parse fail: {e}\n")
        return None


_LEDATIC_ORIGIN = "https://ledatic.org"


def r2_already(key: str, expect_size: int) -> bool:
    """HEAD the live worker route — if it returns 200 with Content-Length
    matching the local file size, the same bytes are already on R2 and we
    can skip the upload."""
    import urllib.request, urllib.error, urllib.parse  # noqa: PLC0415
    # URL-encode each path segment so spaces / non-ASCII don't blow up
    # http.client's validate_path; the worker decodes percent-escapes.
    safe_key = "/".join(urllib.parse.quote(seg, safe="") for seg in key.split("/"))
    url = f"{_LEDATIC_ORIGIN}/{safe_key}"
    req = urllib.request.Request(url, method="HEAD",
        headers={"User-Agent": "Mozilla/5.0 pursue-recheck"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status != 200:
                return False
            cl = resp.headers.get("Content-Length", "0")
            try:
                return int(cl) == expect_size
            except ValueError:
                return False
    except (urllib.error.HTTPError, urllib.error.URLError, OSError):
        return False


_WRANGLER_MAX = 300 * 1024 * 1024  # 300 MiB CLI cap


def r2_upload_multipart(path: Path, key: str) -> bool:
    """For files >300 MiB, route through the worker's multipart endpoints
    (see scrape/upload_big.py).  Same auth (BEACON_TOKEN), splits into
    50 MiB chunks, R2 assembles."""
    here = Path(__file__).resolve().parent
    cmd = ["/opt/homebrew/bin/python3.11", str(here / "upload_big.py"),
           str(path), key]
    r = run(cmd)
    if r.returncode != 0:
        sys.stderr.write(f"  R2 multipart fail {key}: {r.stderr.strip()[:200]}\n")
        return False
    return True


def r2_upload(path: Path, key: str) -> bool:
    """Upload a single file to R2.  Skip if R2 already has a same-size
    object at this key.  Use wrangler PUT for ≤ 300 MiB; fall back to
    worker-multipart for larger."""
    expect_size = path.stat().st_size
    if r2_already(key, expect_size):
        sys.stderr.write(f"  R2 cached {key} ({expect_size} B)\n")
        return True
    if expect_size > _WRANGLER_MAX:
        sys.stderr.write(f"  R2 multipart upload (size {expect_size} B)\n")
        return r2_upload_multipart(path, key)
    cmd = [
        "wrangler", "r2", "object", "put",
        f"{R2_BUCKET}/{key}",
        "--file", str(path),
        "--remote",
    ]
    r = run(cmd)
    if r.returncode != 0:
        sys.stderr.write(f"  R2 fail {key}: {r.stderr.strip()[:200]}\n")
        return False
    return True


def main():
    if not RAW.exists():
        print(f"missing {RAW}", file=sys.stderr); sys.exit(1)

    records = []
    with RAW.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            records.append(json.loads(line))

    downloaded = [r for r in records if r.get("status") == "downloaded"]
    print(f"raw manifest: {len(records)} rows  ({len(downloaded)} downloaded)")

    final_records = []
    for i, rec in enumerate(downloaded, 1):
        local = ROOT / rec["local_path"]
        if not local.exists():
            print(f"[{i}/{len(downloaded)}] MISSING {local}; skip")
            continue
        rel = local.relative_to(ROOT / "files").as_posix()
        r2_pdf_key = f"pursue/files/{rel}"

        # Already-attested check via sentinel.
        att_path = local.with_suffix(local.suffix + ".attestation.json")
        att = None
        if att_path.exists():
            try:
                att = json.loads(att_path.read_text())
            except Exception:  # noqa: BLE001
                att = None
        if att is None:
            print(f"[{i}/{len(downloaded)}] attest {rel}")
            att = attest_one(local)
            if att is None:
                continue
        else:
            print(f"[{i}/{len(downloaded)}] cached attest {rel}")

        # Upload PDF.
        t0 = time.time()
        ok = r2_upload(local, r2_pdf_key)
        if not ok:
            continue
        print(f"   r2  pdf  {local.stat().st_size/1024/1024:.2f} MB  {time.time()-t0:.1f}s")

        # Upload thumbnail (if any).
        thumb_local = rec.get("thumbnail_local", "")
        thumb_rel = ""
        if thumb_local:
            thumb_path = ROOT / thumb_local
            if thumb_path.exists():
                thumb_rel = thumb_path.relative_to(ROOT / "files").as_posix()
                if r2_upload(thumb_path, f"pursue/files/{thumb_rel}"):
                    print(f"   r2  thumb {thumb_path.stat().st_size/1024:.0f} KB")
                else:
                    thumb_rel = ""

        inner = att.get("witness", {})
        beacon = att.get("beacon", {})
        attestation = {
            "pulse_id": inner.get("pulse_id"),
            "value_hex": inner.get("value_hex"),
            "sig": inner.get("sig"),
            "pk_fp": inner.get("pk_fp"),
            "witnessed_at": inner.get("witnessed_at"),
            "beacon_url": beacon.get("url"),
            "beacon_timestamp_utc": beacon.get("timestamp_utc"),
        }

        final_records.append({
            "url": rec["url"],
            "title": rec.get("title", ""),
            "agency": rec.get("agency", ""),
            "release_date": rec.get("release_date", ""),
            "incident_date": rec.get("incident_date", ""),
            "incident_location": rec.get("incident_location", ""),
            "description": rec.get("description", ""),
            "file_type": rec.get("file_type", "pdf"),
            "status": "downloaded",
            "local_path": "files/" + rel,
            "sha256": rec.get("sha256", ""),
            "size_bytes": rec.get("size_bytes", 0),
            "thumbnail_url": rec.get("thumbnail_url", ""),
            "thumbnail_local": ("files/" + thumb_rel) if thumb_rel else "",
            "thumbnail_sha256": rec.get("thumbnail_sha256", ""),
            "thumbnail_size_bytes": rec.get("thumbnail_size_bytes", 0),
            "fetched_at": rec.get("fetched_at", ""),
            "attestation": attestation,
        })

    # Write final manifest.
    OUT_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    with OUT_MANIFEST.open("w", encoding="utf-8") as f:
        for r in final_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\nfinal manifest: {OUT_MANIFEST}  ({len(final_records)} records)")

    # Upload manifest to R2.
    if r2_upload(OUT_MANIFEST, "pursue/manifest.jsonl"):
        print("uploaded pursue/manifest.jsonl to R2")
    else:
        print("manifest R2 upload failed", file=sys.stderr); sys.exit(2)


if __name__ == "__main__":
    main()
