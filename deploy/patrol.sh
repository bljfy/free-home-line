#!/bin/bash
# free-home-line patrol: health-check the ph1 exit on the VM; if health.py
# changes the winner, rebind the relay and refresh the hosted subscription.
set -u
cd "$HOME/free-home-line" || exit 1
exec 9>/tmp/fhl-patrol.lock
flock -n 9 || exit 0
LOG="$HOME/patrol.log"
ts() { date '+%F %T'; }
sig() {
  python3 -c "import json; w=(json.load(open('scripts/creds-ph.json')).get('winner') or {}); print(w.get('exit_ip',''), w.get('proxy_host',''), w.get('https_proxy_port',''))" 2>/dev/null
}

BEFORE=$(sig)
echo "[$(ts)] patrol start, winner: $BEFORE" >> "$LOG"
timeout 2400 python3 scripts/health.py >> "$LOG" 2>&1
AFTER=$(sig)
echo "[$(ts)] patrol end, winner: $AFTER" >> "$LOG"

if [ "$BEFORE" != "$AFTER" ] && [ -n "$AFTER" ]; then
  echo "[$(ts)] winner changed, rebinding relay" >> "$LOG"
  if ! python3 deploy/patrol_rebind.py >> "$LOG" 2>&1; then
    echo "[$(ts)] rebind failed; relay left on previous config" >> "$LOG"
    exit 1
  fi
  CFG=$(cat deploy/private/out-ph/relay-config.json)
  sudo docker rm -f notes-sync >> "$LOG" 2>&1
  sudo docker run -d --name notes-sync --restart unless-stopped \
    -p 127.0.0.1:3000:3000 -e CONFIG_JSON="$CFG" -e SELFPROBE_MS=60000 \
    ghcr.io/bljfy/notes-sync:latest >> "$LOG" 2>&1
  for f in /srv/sub/*.yaml; do sudo cp deploy/private/out-ph/subscription.yaml "$f"; done
  sleep 5
  curl -s -o /dev/null -w "root:%{http_code}\n" https://notes-sync-bljfy.eastasia.cloudapp.azure.com/ >> "$LOG"
  echo "[$(ts)] rebind done" >> "$LOG"
fi
