# pursue

Single Rail binary that keeps a tamper-evident mirror of a public U.S.
government document archive (the Department of War's PURSUE release): every
file content-addressed, every record signed with Ed25519.

- Pure Rail: no curl, no SQLite, no libcrypto, no headless browser
- Native TLS 1.3 via `stdlib/https_client.rail`
- SHA-256 in pure Rail
- Every record signed against ledatic.org/entropy/pulse + fleet0 witness key
- Append-only JSONL manifest, recoverable from torn writes

## Build

```
cd ~/projects/rail
./rail_native ~/projects/pursue/src/main.rail
cp /tmp/rail_out ~/projects/pursue/pursue
```

## Run

```
./pursue discover                    # fetch index, append new records
./pursue sync                        # download pending, hash, attest, write
./pursue verify                      # re-hash every local file vs manifest
./pursue serve --port 8080           # read-only status + browse
./pursue status                      # summary counts
```

## Manifest schema

`manifest/pursue.jsonl`: one JSON object per line, append-only. Fields:

| field | meaning |
| --- | --- |
| `url` | source URL on war.gov |
| `case_id`, `agency`, `release_date`, `incident_date`, `incident_location`, `file_type` | provenance |
| `discovered_at` | ISO-8601 UTC when pursue first saw the record |
| `status` | `pending` \| `downloaded` \| `failed` \| `gone` |
| `local_path`, `sha256`, `size_bytes`, `downloaded_at` | populated after sync |
| `attestation` | `{pulse_id, value_hex, sig, pk_fp, witnessed_at}` from fleet0 |
| `last_error`, `superseded_by_url` | recovery / supersession tracking |

Updates re-append; readers always take the most recent record per URL.

## Attestation

Each downloaded file is bound to:

1. `sha256(file_bytes)`
2. The current pulse from <https://ledatic.org/entropy/pulse>
3. An Ed25519 signature from fleet0 witness key

Same primitive that signs every Rail release, every test run, every
self-compile fixed point. See `~/projects/rail-https/tools/attest/`.
