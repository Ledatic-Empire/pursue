#!/usr/bin/env bash
# recheck.sh — daily idempotent re-mirror of war.gov/UFO.
#
# Pre-conditions (one-time setup, not enforced here):
#   1. Safari has "Allow JavaScript from Apple Events" enabled
#      (Settings → Developer).
#   2. The relay's self-signed cert (scrape/cert/cert.pem) is trusted
#      in the user's login keychain — see notes in scrape/.
#   3. Cloudflare API token at ~/.fleet/cf_token (falls back to ~/Desktop/rings;
#      ~/.fleet is readable under launchd, Desktop is TCC-blocked there).
#   4. Beacon token at ~/.ledatic/entropy/beacon_token.
#
# What this does:
#   * Skip-and-exit if Safari isn't running (avoid spawning it from cron).
#   * Make sure a war.gov/UFO tab exists; open one if not.
#   * Refresh the in-page CSV manifest (via Safari fetch, into local copy).
#   * Run batch_fetch.py — idempotent, only mirrors new URLs.
#   * If anything new was mirrored, run attest_and_upload.py and re-upload
#     the manifest to R2.
#   * Log to ~/.ledatic/log/aliens-recheck.log.

set -uo pipefail

ROOT="$HOME/projects/pursue"
SCRAPE="$ROOT/scrape"
LOGDIR="$HOME/.ledatic/log"
LOG="$LOGDIR/aliens-recheck.log"
mkdir -p "$LOGDIR"

ts() { date -u "+%Y-%m-%dT%H:%M:%SZ"; }
log() { echo "[$(ts)] $*" >> "$LOG"; }

log "── recheck start ──"

# 1. Safari must already be running. We do NOT spawn it — cron-spawning a
#    GUI app while the user is away is intrusive.
if ! pgrep -x Safari >/dev/null 2>&1; then
  log "Safari not running; skip."
  exit 0
fi

# 2. Ensure war.gov/UFO tab exists AND is the front-window's current tab.
osascript >/dev/null 2>&1 <<'OS'
tell application "Safari"
  activate
  set targetTab to missing value
  repeat with t in tabs of front window
    if (URL of t as string) contains "war.gov/UFO" then
      set targetTab to t
      exit repeat
    end if
  end repeat
  if targetTab is missing value then
    set targetTab to (make new tab at end of tabs of front window with properties {URL:"https://www.war.gov/UFO/"})
  end if
  set current tab of front window to targetTab
end tell
OS

# Give the SPA a moment to load if we just opened the tab.
sleep 6

# Debug: confirm the active tab really is war.gov before issuing fetches.
ACTIVE_URL=$(osascript -e 'tell application "Safari" to do JavaScript "location.href" in current tab of front window' 2>/dev/null)
log "active tab URL: $ACTIVE_URL"
if [[ "$ACTIVE_URL" != *"war.gov"* ]]; then
  log "active tab is not war.gov; abort."
  exit 1
fi

# 3. Refresh the local CSV from inside Safari's session, in case war.gov
#    re-rolled it (different file IDs, new release_2/, etc.).
#    Reset the marker to empty before the fetch so we can poll for completion.
osascript >/dev/null 2>&1 <<'OS'
tell application "Safari"
  do JavaScript "window.__csv = ''; window.__csvErr = ''; fetch('/Portals/1/Interactive/2026/UFO/uap-csv.csv', {credentials:'include'}).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.text(); }).then(t => window.__csv = t).catch(e => window.__csvErr = String(e.message || e))" in current tab of front window
end tell
OS

# Poll for completion (up to 30 s; warm fetches finish in ~1 s, cold ~3-6 s).
NEW_LEN=0
ERR=""
for i in $(seq 1 30); do
  sleep 1
  NEW_LEN=$(osascript -e 'tell application "Safari" to do JavaScript "(window.__csv && window.__csv.length) || 0" in current tab of front window' 2>/dev/null | tr -d '\n' | sed 's/E+/e+/' | awk '{printf "%d\n", $1}')
  if [ "${NEW_LEN:-0}" -gt 1000 ]; then break; fi
  ERR=$(osascript -e 'tell application "Safari" to do JavaScript "window.__csvErr || \"\"" in current tab of front window' 2>/dev/null | tr -d '\n')
  if [ -n "$ERR" ]; then
    log "fetch error from Safari: $ERR; abort."
    exit 1
  fi
done

if [ "${NEW_LEN:-0}" -lt 1000 ]; then
  log "CSV fetch timed out (len=$NEW_LEN); abort."
  exit 1
fi

# Pull in chunks (osascript handles a 1MB+ string fine but stay defensive).
TMP_CSV="$SCRAPE/uap-csv.csv.new"
> "$TMP_CSV"
OFF=0
CHUNK=200000
while [ $OFF -lt $NEW_LEN ]; do
  END=$((OFF + CHUNK))
  if [ $END -gt $NEW_LEN ]; then END=$NEW_LEN; fi
  osascript -e "tell application \"Safari\" to do JavaScript \"window.__csv.slice($OFF, $END)\" in current tab of front window" >> "$TMP_CSV" 2>/dev/null
  OFF=$END
done
# Strip trailing newlines AppleScript adds.
perl -0777 -i -pe 's/\n\z//' "$TMP_CSV" 2>/dev/null

if [ ! -s "$TMP_CSV" ]; then
  log "CSV pull empty; abort."
  rm -f "$TMP_CSV"
  exit 1
fi

# Diff the CSV; only run if changed.
PREV_HASH=""
[ -f "$SCRAPE/uap-csv.csv" ] && PREV_HASH=$(shasum -a 256 "$SCRAPE/uap-csv.csv" | cut -d' ' -f1)
NEW_HASH=$(shasum -a 256 "$TMP_CSV" | cut -d' ' -f1)
if [ "$PREV_HASH" = "$NEW_HASH" ]; then
  log "CSV unchanged ($NEW_HASH); nothing to mirror."
  rm -f "$TMP_CSV"
  exit 0
fi
log "CSV changed ($PREV_HASH → $NEW_HASH); mirror cycle."
mv "$TMP_CSV" "$SCRAPE/uap-csv.csv"

# 4. Make sure relay is running.
if ! curl -sf --max-time 2 "https://localhost:8767/health" >/dev/null 2>&1; then
  log "relay not running; starting."
  ( cd "$ROOT" && /opt/homebrew/bin/python3.11 scrape/relay.py files 8767 ) >> "$LOG" 2>&1 &
  RELAY_PID=$!
  sleep 2
  STARTED_RELAY=1
else
  STARTED_RELAY=0
fi

# 5. Run batch_fetch (idempotent — skips already-downloaded URLs).
log "batch_fetch start"
( cd "$ROOT" && /opt/homebrew/bin/python3.11 -u scrape/batch_fetch.py ) >> "$LOG" 2>&1
log "batch_fetch done"

# 5b. Pull DVIDS-hosted videos directly (no Akamai relay needed).
log "fetch_videos start"
( cd "$ROOT" && /opt/homebrew/bin/python3.11 -u scrape/fetch_videos.py ) >> "$LOG" 2>&1
log "fetch_videos done"

# 6. Run attest_and_upload (idempotent — uses .attestation.json sentinel
#    + already-on-R2 dedup is implicit since wrangler PUT just overwrites).
export CLOUDFLARE_API_TOKEN=$(cat "$HOME/.fleet/cf_token" 2>/dev/null || cat "$HOME/Desktop/rings")
export CLOUDFLARE_ACCOUNT_ID=2acd6ceb3a0c57f1f2b470433d94bc87
export PYTHONUNBUFFERED=1
log "attest_and_upload start"
( cd "$ROOT" && /opt/homebrew/bin/python3.11 -u scrape/attest_and_upload.py ) >> "$LOG" 2>&1
log "attest_and_upload done"

# 7. Stop relay (if we started it).
if [ "$STARTED_RELAY" = "1" ]; then
  pkill -f "scrape/relay.py" 2>/dev/null
  log "relay stopped"
fi

# 8. Regenerate the OG card with fresh counts.
( cd "$HOME/projects/ledatic-site" && /opt/homebrew/bin/python3.11 _shared/img/gen_aliens_og.py ) >> "$LOG" 2>&1

# 9. Deploy the OG image only (HTML doesn't change between recheck cycles).
( cd "$HOME/projects/ledatic-site" && CF_TOKEN=$(cat "$HOME/.fleet/cf_token" 2>/dev/null || cat "$HOME/Desktop/rings") DEPLOY_SKIP_PHYSICS_GATE=1 ./deploy.sh _shared/img/aliens-og.png ) >> "$LOG" 2>&1

log "── recheck done ──"
