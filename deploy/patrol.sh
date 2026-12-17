#!/bin/bash
# free-home-line patrol v3 (multi-line):
# For each line: ensure_live checks the winner endpoint still egresses
# correctly; healthy lines are left untouched (health.py cycles the single
# proxy slot, so it must not run when healthy). Recreated endpoints trigger
# a rebind. Only when a provider itself is dead does health.py run (once,
# covering all accounts), then ensure_live + rebind again.
set -u
cd "$HOME/free-home-line" || exit 1
exec 9>/tmp/fhl-patrol.lock
flock -n 9 || exit 0
LOG="$HOME/patrol.log"
ts() { date '+%F %T'; }

# label creds country
LINES="ph1 creds-ph.json PH
jp1 creds-jp.json JP
us1 creds-us.json US
sg1 creds-sg.json SG"

endpoint_of() { # creds-file -> want ur_host
  python3 -c "import json,sys; w=(json.load(open(sys.argv[1])).get('winner') or {}); print((w.get('auth_token','').lower()+'.'+w.get('proxy_host','')) if w.get('proxy_host') else '')" "scripts/$1" 2>/dev/null
}
bound_of() { # label -> current ur_host in deployment
  python3 -c "import json,sys; d=json.load(open('deploy/private/deployment.json')); print([l.get('ur_host','') for l in d['lines'] if l.get('id')==sys.argv[1]][0])" "$1" 2>/dev/null
}

redeploy() {
  local cfg
  cfg=$(cat deploy/private/out/relay-config.json)
  sudo docker rm -f notes-sync >> "$LOG" 2>&1
  sudo docker run -d --name notes-sync --restart unless-stopped \
    -p 127.0.0.1:3000:3000 -e CONFIG_JSON="$cfg" -e SELFPROBE_MS=60000 \
    ghcr.io/bljfy/notes-sync:latest >> "$LOG" 2>&1
  for f in /srv/sub/*.yaml; do sudo cp deploy/private/out/subscription.yaml "$f"; done
  for f in /srv/sub/*-v2ray.txt; do [ -e "$f" ] && sudo cp deploy/private/out/v2ray-sub.txt "$f"; done
  sleep 5
  curl -s -o /dev/null -w "root:%{http_code}\n" https://notes-sync-bljfy.eastasia.cloudapp.azure.com/ >> "$LOG"
  echo "[$(ts)] redeploy done" >> "$LOG"
}

echo "[$(ts)] patrol start" >> "$LOG"
changed=0
dead=0
while read -r label creds country; do
  [ -f "scripts/$creds" ] || continue
  FHL_CREDS="$creds" FHL_COUNTRY="$country" python3 deploy/ensure_live.py >> "$LOG" 2>&1
  rc=$?
  if [ $rc -eq 1 ]; then
    echo "[$(ts)] $label provider dead" >> "$LOG"
    dead=1
  elif [ $rc -eq 2 ]; then
    changed=1
  fi
done <<EOF
$LINES
EOF

if [ $dead -eq 1 ]; then
  echo "[$(ts)] running health.py" >> "$LOG"
  timeout 3600 python3 scripts/health.py >> "$LOG" 2>&1
  while read -r label creds country; do
    [ -f "scripts/$creds" ] || continue
    FHL_CREDS="$creds" FHL_COUNTRY="$country" python3 deploy/ensure_live.py >> "$LOG" 2>&1
    rc=$?
    if [ $rc -eq 2 ]; then changed=1; fi
    if [ $rc -eq 1 ]; then echo "[$(ts)] $label still down after health" >> "$LOG"; fi
  done <<EOF
$LINES
EOF
fi

# Rebind any line whose bound endpoint differs from its winner endpoint.
while read -r label creds country; do
  [ -f "scripts/$creds" ] || continue
  want=$(endpoint_of "$creds")
  have=$(bound_of "$label")
  if [ -n "$want" ] && [ "$want" != "$have" ]; then
    echo "[$(ts)] $label endpoint changed ($have -> $want), rebinding" >> "$LOG"
    if python3 deploy/patrol_rebind.py "$label" >> "$LOG" 2>&1; then
      changed=1
    else
      echo "[$(ts)] $label rebind failed; relay left on previous config" >> "$LOG"
    fi
  fi
done <<EOF
$LINES
EOF

if [ $changed -eq 1 ]; then
  redeploy
  echo "[$(ts)] patrol end (rebound/redeployed)" >> "$LOG"
else
  echo "[$(ts)] patrol end (all healthy, no action)" >> "$LOG"
fi
