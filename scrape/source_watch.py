#!/usr/bin/env python3
"""source_watch.py — daily integrity sweep against war.gov.

For each record in the published manifest, drive Safari to refetch the
source URL, compare the freshly-hashed bytes to the manifest's recorded
sha256, and:

  * If the hash MATCHES → record a heartbeat (count, no per-record row).
  * If the hash DRIFTS → save the divergent bytes under
    files/_drift/<agency>/<basename>.<observed_sha8>.<ext>, run the
    fleet0 attestation pipeline on them, and append a row to
    scrape/drift.jsonl.
  * If war.gov returns 404 / non-200 → record a "missing" event.

Output:
  scrape/source_check.json — single object summarizing the latest run
                             (last_run_ts, total, match, drift, missing,
                              error, drift_records, pulse_id, sig over
                              the canonical summary).
  scrape/drift.jsonl       — append-only divergence log.

The watchdog NEVER overwrites mirrored bytes in files/<agency>/. It
writes only into files/_drift/ and the two summary files. The page at
ledatic.org/aliens reads source_check.json + drift.jsonl from R2 to
render the watchdog banner + per-record drift indicator.

Prereqs:
  * relay.py running on https://localhost:8767 with files_dir=/tmp/...
  * Safari open on https://www.war.gov/UFO/
  * fleet0 attestation pipeline reachable (Pi witness on :9102)

Usage:
  python3 scrape/source_watch.py [--limit N] [--skip-large MB]
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from batch_fetch import safari_fetch_to_relay  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "scrape/pursue.jsonl"
DRIFT_LOG = ROOT / "scrape/drift.jsonl"
CHECK_OUT = ROOT / "scrape/source_check.json"
DRIFT_DIR = ROOT / "files/_drift"
RELAY_TMP = Path("/tmp/source_watch_tmp")
ATTEST_SH = Path.home() / "projects/rail-https/tools/attest/attest.sh"

PER_FILE_TIMEOUT = 240
INTER_FILE_SLEEP = 0.4  # be polite to Akamai


def load_manifest() -> list[dict]:
    return [json.loads(l) for l in MANIFEST.read_text().splitlines() if l.strip()]


def attest_drift(path: Path) -> dict | None:
    out = path.with_suffix(path.suffix + ".attestation.json")
    r = subprocess.run([str(ATTEST_SH), str(path), str(out)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(f"  drift attest fail: {r.stderr.strip()[:200]}\n")
        return None
    try:
        return json.loads(out.read_text())
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"  drift attest parse fail: {e}\n")
        return None


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=0,
                   help="cap number of records (0 = all)")
    p.add_argument("--skip-large", type=int, default=0,
                   help="skip records whose size_bytes exceeds N MiB")
    args = p.parse_args()

    all_records = load_manifest()
    # Only war.gov-hosted assets are reachable from the Safari at-war.gov
    # context. DVIDS-hosted videos (file_type=mp4) need a separate drift
    # check via fetch_videos.py path; for now we skip them to keep the
    # daily run honest (errors-on-skip would muddy the signal).
    deferred_video = [r for r in all_records
                      if r.get("file_type","").lower() == "mp4"
                      or "war.gov" not in r.get("url","")]
    records = [r for r in all_records if r not in deferred_video]
    if args.limit:
        records = records[:args.limit]
    if args.skip_large:
        cutoff = args.skip_large * 1024 * 1024
        records = [r for r in records if r.get("size_bytes", 0) <= cutoff]

    print(f"watchdog: checking {len(records)} records "
          f"({len(deferred_video)} deferred — non-war.gov)")
    started_at = int(time.time())
    matches = 0
    drifts: list[dict] = []
    missing: list[dict] = []
    errors: list[dict] = []

    for i, rec in enumerate(records, 1):
        url = rec.get("url", "")
        manifest_sha = rec.get("sha256", "")
        manifest_size = rec.get("size_bytes", 0)
        local_path = rec.get("local_path", "")
        if not url or not manifest_sha:
            errors.append({"local_path": local_path, "reason": "no url/sha"})
            continue

        # Use a per-record relay name so concurrent corruption is impossible.
        relay_name = f"watch.{i:04d}.{Path(local_path).name}"
        print(f"[{i}/{len(records)}] {Path(local_path).name} ({manifest_size}B)")
        resp = safari_fetch_to_relay(url, relay_name, max_seconds=PER_FILE_TIMEOUT)
        time.sleep(INTER_FILE_SLEEP)

        if "error" in resp:
            err = resp["error"]
            # 'http 404' / 'http 410' → upstream missing.
            if err.startswith("http "):
                code = err.split()[1] if len(err.split()) > 1 else "?"
                if code in ("404", "410", "451"):
                    missing.append({"url": url, "local_path": local_path, "code": code})
                    print(f"   MISSING upstream {code}")
                    continue
            errors.append({"url": url, "local_path": local_path, "reason": err})
            print(f"   ERR {err}")
            continue

        observed_sha = resp.get("sha256", "")
        observed_size = resp.get("size", 0)
        if observed_sha == manifest_sha and observed_size == manifest_size:
            matches += 1
            # discard the relay copy
            try: (RELAY_TMP / relay_name).unlink()
            except FileNotFoundError: pass
            continue

        # DRIFT — preserve the divergent bytes under files/_drift/.
        agency = rec.get("agency", "UNKNOWN").lower()
        basename = Path(local_path).name
        stem, dot, ext = basename.rpartition(".")
        drift_name = f"{stem}.{observed_sha[:8]}.{ext}" if dot else f"{basename}.{observed_sha[:8]}"
        drift_target_dir = DRIFT_DIR / agency
        drift_target_dir.mkdir(parents=True, exist_ok=True)
        drift_path = drift_target_dir / drift_name
        flat_relay = RELAY_TMP / relay_name
        if not flat_relay.exists():
            errors.append({"url": url, "local_path": local_path,
                           "reason": "relay file missing post-fetch"})
            continue
        shutil.move(str(flat_relay), str(drift_path))
        print(f"   DRIFT  observed={observed_sha[:16]} (manifest={manifest_sha[:16]})")
        print(f"          saved to {drift_path.relative_to(ROOT)}")

        # Attest the divergent bytes for time-bound proof.
        att = attest_drift(drift_path)
        att_block = None
        if att is not None:
            w = att.get("witness", {})
            b = att.get("beacon", {})
            att_block = {
                "pulse_id": w.get("pulse_id"),
                "value_hex": w.get("value_hex"),
                "sig": w.get("sig"),
                "pk_fp": w.get("pk_fp"),
                "witnessed_at": w.get("witnessed_at"),
                "beacon_url": b.get("url"),
                "beacon_timestamp_utc": b.get("timestamp_utc"),
            }

        drift_event = {
            "first_seen_at": int(time.time()),
            "url": url,
            "manifest_local_path": local_path,
            "manifest_sha256": manifest_sha,
            "manifest_size_bytes": manifest_size,
            "observed_sha256": observed_sha,
            "observed_size_bytes": observed_size,
            "drift_local_path": str(drift_path.relative_to(ROOT)),
            "attestation": att_block,
        }
        drifts.append(drift_event)
        with DRIFT_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(drift_event, ensure_ascii=False) + "\n")

    completed_at = int(time.time())
    summary = {
        "kind": "ledatic.source_check",
        "version": 1,
        "started_at": started_at,
        "completed_at": completed_at,
        "duration_s": completed_at - started_at,
        "total_records": len(all_records),
        "total_checked": len(records),
        "deferred_video_count": len(deferred_video),
        "match_count": matches,
        "drift_count": len(drifts),
        "missing_count": len(missing),
        "error_count": len(errors),
        "drift_records": [{
            "url": d["url"],
            "manifest_local_path": d["manifest_local_path"],
            "manifest_sha256": d["manifest_sha256"],
            "observed_sha256": d["observed_sha256"],
            "drift_local_path": d["drift_local_path"],
            "first_seen_at": d["first_seen_at"],
            "attestation": d["attestation"],
        } for d in drifts],
        "missing_records": missing,
        "error_records": errors,
    }

    CHECK_OUT.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print()
    print(f"checked: {len(records)}")
    print(f"  match:   {matches}")
    print(f"  drift:   {len(drifts)}")
    print(f"  missing: {len(missing)}")
    print(f"  error:   {len(errors)}")
    print(f"summary → {CHECK_OUT.relative_to(ROOT)}")
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
