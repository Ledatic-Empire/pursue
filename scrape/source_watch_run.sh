#!/usr/bin/env bash
# source_watch_run.sh — daily watchdog driver.
#
# Ensures Safari is open at war.gov, the relay is running, then invokes
# source_watch.py and uploads the resulting summary + any drift bytes
# to R2. Designed to be cronned via com.ledatic.pursue_source_watch.
#
# Logs to ~/Library/Logs/ledatic/pursue_source_watch.log.

set -uo pipefail

ROOT="$HOME/projects/pursue"
LOG_DIR="$HOME/Library/Logs/ledatic"
LOG="$LOG_DIR/pursue_source_watch.log"
RELAY_TMP="/tmp/source_watch_tmp"
RELAY_LOG="/tmp/source_watch_relay.log"
RELAY_PORT=8767
WAR_GOV_URL="https://www.war.gov/UFO/"

mkdir -p "$LOG_DIR" "$RELAY_TMP"
ts() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }
log() { printf '%s %s\n' "$(ts)" "$*" >> "$LOG"; }

log "----- run start -----"

# 1. Ensure relay is up.
if ! lsof -i :$RELAY_PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
  log "relay not running; starting"
  cd "$ROOT/scrape" && nohup /opt/homebrew/bin/python3.11 relay.py "$RELAY_TMP" $RELAY_PORT \
    > "$RELAY_LOG" 2>&1 &
  sleep 3
  if ! lsof -i :$RELAY_PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
    log "ERROR: relay failed to start; abort"
    exit 2
  fi
fi

# 2. Ensure Safari is open at war.gov. (One-shot AppleScript; fails closed.)
osascript <<'AS' >>"$LOG" 2>&1 || { log "ERROR: Safari setup failed; abort"; exit 3; }
tell application "Safari"
  if (count of windows) = 0 then
    make new document with properties {URL:"https://www.war.gov/UFO/"}
  else
    set cur to URL of current tab of front window
    if cur is missing value or cur does not start with "https://www.war.gov" then
      set URL of current tab of front window to "https://www.war.gov/UFO/"
    end if
  end if
end tell
AS

# Give Safari time to land + run any required JS.
sleep 6

# 3. Sanity-check that JS-from-AppleEvents still works.
probe=$(osascript -e 'tell application "Safari" to do JavaScript "1+1" in current tab of front window' 2>>"$LOG")
if [ "$probe" != "2.0" ] && [ "$probe" != "2" ]; then
  log "ERROR: Safari JS-from-AppleEvents not responding (got '$probe'); abort"
  exit 4
fi

# 4. Run the watchdog.
log "running source_watch.py --skip-large 100"
cd "$ROOT" && /opt/homebrew/bin/python3.11 scrape/source_watch.py --skip-large 100 \
  >>"$LOG" 2>&1
rc=$?
log "source_watch.py exit=$rc"

# 5. Upload summary + drift log to R2.
TOKEN_FILE="$HOME/.fleet/cf_token"; [ -f "$TOKEN_FILE" ] || TOKEN_FILE="$HOME/Desktop/rings"
if [ ! -f "$TOKEN_FILE" ]; then
  log "no CF token at $TOKEN_FILE; skipping upload"
  exit 0
fi
export CLOUDFLARE_API_TOKEN
CLOUDFLARE_API_TOKEN=$(cat "$TOKEN_FILE")

upload() {
  local file=$1 key=$2 ctype=$3
  if [ ! -f "$file" ]; then return 0; fi
  if /opt/homebrew/bin/wrangler r2 object put "ledatic-reports/$key" \
        --file "$file" --remote --content-type="$ctype" >>"$LOG" 2>&1; then
    log "r2 ok: $key ($(wc -c <"$file") B)"
  else
    log "r2 fail: $key"
  fi
}

upload "$ROOT/scrape/source_check.json" "pursue/source_check.json" "application/json"
upload "$ROOT/scrape/drift.jsonl"        "pursue/drift.jsonl"        "application/jsonl"

# 6. Upload any new drift artifact bytes (idempotent — wrangler skip-on-same-size handled in attest_and_upload's r2_already, but for v1 we just put unconditionally; drift events are rare).
if [ -d "$ROOT/files/_drift" ]; then
  while IFS= read -r drift_file; do
    rel=${drift_file#"$ROOT/"}
    upload "$drift_file" "pursue/$rel" "application/octet-stream"
  done < <(find "$ROOT/files/_drift" -type f \( ! -name '*.attestation.json' \))
  while IFS= read -r side; do
    rel=${side#"$ROOT/"}
    upload "$side" "pursue/$rel" "application/json"
  done < <(find "$ROOT/files/_drift" -type f -name '*.attestation.json')
fi

log "----- run end (exit $rc) -----"
exit $rc
