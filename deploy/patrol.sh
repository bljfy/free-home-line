#!/bin/bash
# free-home-line patrol v2:
# 1) ensure_live: if the winner endpoint still egresses correctly, do nothing
#    (health.py cycles the single proxy slot, so it must not run when healthy).
# 2) If the endpoint was recreated, rebind the relay to the new endpoint.
# 3) Only when the provider itself is dead, run health.py (failover/rescreen),
#    then ensure_live + rebind again.
set -u
cd "$HOME/free-home-line" || exit 1
exec 9>/tmp/fhl-patrol.lock
flock -n 9 || exit 0
LOG="$HOME/patrol.log"
ts() { date '+%F %T'; }

rebind_if_needed() {
  local want have
  want=$(python3 -c "import json; w=(json.load(open('scripts/creds-ph.json')).get('winner') or {}); print((w.get('auth_token','').lower()+'.'+w.get('proxy_host','')) if w.get('proxy_host') else '')" 2>/dev/null)
  have=$(python3 -c "import json; d=json.load(open('deploy/private/deployment-ph.json')); print([l.get('ur_host','') for l in d['lines'] if l.get('id')=='ph1'][0])" 2>/dev/null)
  if [ -z "$want" ] || [ "$want" = "$have" ]; then
    return 0
  fi
  echo "[$(ts)] endpoint changed ($have -> $want), rebinding" >> "$LOG"
  if ! python3 deploy/patrol_rebind.py >> "$LOG" 2>&1; then
    echo "[$(ts)] rebind failed; relay left on previous config" >> "$LOG"
    return 1
  fi
  local cfg
  cfg=$(cat deploy/private/out-ph/relay-config.json)
  sudo docker rm -f notes-sync >> "$LOG" 2>&1
  sudo docker run -d --name notes-sync --restart unless-stopped \
    -p 127.0.0.1:3000:3000 -e CONFIG_JSON="$cfg" -e SELFPROBE_MS=60000 \
    ghcr.io/bljfy/notes-sync:latest >> "$LOG" 2>&1
  for f in /srv/sub/*.yaml; do sudo cp deploy/private/out-ph/subscription.yaml "$f"; done
  for f in /srv/sub/*-v2ray.txt; do [ -e "$f" ] && sudo cp deploy/private/out-ph/v2ray-sub.txt "$f"; done
  sleep 5
  curl -s -o /dev/null -w "root:%{http_code}\n" https://notes-sync-bljfy.eastasia.cloudapp.azure.com/ >> "$LOG"
  echo "[$(ts)] rebind done" >> "$LOG"
}

echo "[$(ts)] patrol start" >> "$LOG"
python3 deploy/ensure_live.py >> "$LOG" 2>&1
rc=$?
if [ $rc -eq 0 ]; then
  echo "[$(ts)] healthy, no action" >> "$LOG"
  exit 0
fi
if [ $rc -eq 2 ]; then
  rebind_if_needed
  echo "[$(ts)] patrol end (endpoint recreated)" >> "$LOG"
  exit 0
fi

echo "[$(ts)] provider dead, running health.py" >> "$LOG"
timeout 2400 python3 scripts/health.py >> "$LOG" 2>&1
python3 deploy/ensure_live.py >> "$LOG" 2>&1
rc=$?
if [ $rc -eq 0 ] || [ $rc -eq 2 ]; then
  rebind_if_needed
  echo "[$(ts)] patrol end (recovered via health)" >> "$LOG"
  exit 0
fi
echo "[$(ts)] patrol end: still down, will retry next cycle" >> "$LOG"
exit 1
