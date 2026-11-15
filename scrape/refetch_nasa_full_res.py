#!/usr/bin/env python3
"""Refetch the 6 NASA full-res JPGs that were corrupted by the
batch_fetch.py thumbnail/primary path-collision bug.

For each affected record: drive Safari to fetch the full-res URL,
verify the bytes hash to the manifest's `sha256`, atomically replace
the thumbnail-bytes file at files/nasa/<name>.jpg.

Does NOT touch attestations (sigs were taken over the full-res hash;
once bytes match, they validate again).
Does NOT upload to R2 — separate step after local verify.

Run: python3 scrape/refetch_nasa_full_res.py
Prereq: relay running on https://localhost:8767, Safari open at war.gov.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

# Reuse the production helper.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from batch_fetch import safari_fetch_to_relay, FILES_DIR  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "scrape" / "pursue.jsonl"

TARGETS = {
    "nasa-uap-vm1-apollo-12-1969.jpg",
    "nasa-uap-vm2-apollo-12-1969.jpg",
    "nasa-uap-vm3-apollo-12-1969.jpg",
    "nasa-uap-vm4-apollo-12-1969.jpg",
    "nasa-uap-vm5-apollo-12-1969.jpg",
    "nasa-uap-vm6-apollo-17-1972.jpg",
}


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    records = []
    for line in MANIFEST.read_text().splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        if Path(d.get("local_path", "")).name in TARGETS:
            records.append(d)

    if len(records) != len(TARGETS):
        print(f"WARN: matched {len(records)} of {len(TARGETS)} target records", file=sys.stderr)

    results = []
    for i, d in enumerate(records, 1):
        url = d["url"]
        basename = Path(d["local_path"]).name
        expected_sha = d["sha256"]
        expected_size = d["size_bytes"]
        # Use a refetch-prefixed name in flat FILES_DIR so we don't
        # collide with any existing file there.
        relay_name = f"refetch.{basename}"

        print(f"[{i}/{len(records)}] {basename}")
        print(f"   GET {url}")
        t0 = time.time()
        resp = safari_fetch_to_relay(url, relay_name, max_seconds=180)
        dt = time.time() - t0
        if "error" in resp:
            print(f"   FAIL ({dt:.1f}s): {resp['error']}")
            results.append((basename, "fail", resp["error"]))
            continue
        actual_sha = resp.get("sha256", "")
        actual_size = resp.get("size", 0)
        print(f"   got {actual_size} B in {dt:.1f}s, sha {actual_sha[:16]}…")

        if actual_sha != expected_sha or actual_size != expected_size:
            print(f"   sha/size MISMATCH against manifest")
            print(f"     manifest: sha={expected_sha[:16]}… size={expected_size}")
            print(f"     got:      sha={actual_sha[:16]}… size={actual_size}")
            results.append((basename, "hash_mismatch", actual_sha))
            # Leave the bad refetch file in place for inspection.
            continue

        # Atomic replace into final location.
        flat = FILES_DIR / relay_name
        target = ROOT / d["local_path"]
        os.replace(flat, target)
        print(f"   ✓ overwrote {target.relative_to(ROOT)}")
        results.append((basename, "ok", actual_sha))

    print()
    print("--- summary ---")
    okc = sum(1 for r in results if r[1] == "ok")
    print(f"ok: {okc}/{len(records)}")
    for basename, status, info in results:
        print(f"  [{status:14}] {basename}  {info[:16] if isinstance(info, str) else info}")

    return 0 if okc == len(records) else 1


if __name__ == "__main__":
    sys.exit(main())
