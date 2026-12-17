#!/usr/bin/env bash
# free-home-line VM bootstrap (Azure for Students VM, Ubuntu 24.04).
# Run as the admin user (azureuser) with sudo available.
# Secrets are NOT in this script: creds-ph.json and the real relay config are
# copied in separately over SSH and kept mode 600.
set -euo pipefail

FQDN="${1:?usage: vm-setup.sh <vm-fqdn>}"

sudo apt-get update -y
sudo apt-get install -y python3 curl git docker.io caddy
sudo systemctl enable --now docker caddy

# Repo (public) for screening scripts and tools.
if [ ! -d "$HOME/free-home-line" ]; then
  git clone https://github.com/bljfy/free-home-line.git "$HOME/free-home-line"
fi
cd "$HOME/free-home-line"
git pull --ff-only || true

echo "Bootstrap done. Next steps (done over SSH by the operator):"
echo "  1. scp creds-ph.json -> scripts/creds-ph.json (chmod 600)"
echo "  2. Verify one UR egress read manually before full screening"
echo "     (screen.py sleeps 15min x16 on repeated timeouts)."
echo "  3. FHL_COUNTRY=PH FHL_CREDS=creds-ph.json FHL_SUFFIX=-ph1 python3 scripts/screen.py screen"
echo "     then ippure_test.py, then screen.py finalize"
echo "  4. Fill deploy/private/deployment-ph.json with winner + relay_host=$FQDN,"
echo "     run tools/generate_subscription.py"
echo "  5. docker run -d --name notes-sync --restart unless-stopped -p 127.0.0.1:3000:3000 \\"
echo "       -e CONFIG_JSON=\"\$(cat deploy/private/out-ph/relay-config.json)\" \\"
echo "       -e SELFPROBE_MS=60000 ghcr.io/bljfy/notes-sync:latest"
echo "  6. Caddyfile: $FQDN { reverse_proxy 127.0.0.1:3000 }  -> systemctl reload caddy"
