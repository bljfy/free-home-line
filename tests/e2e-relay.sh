#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

SINGBOX_BIN=${SINGBOX_BIN:-"$PWD/bin/sing-box"}
[ -x "$SINGBOX_BIN" ] || { echo "sing-box not found; run bash setup.sh first" >&2; exit 1; }
[ -d relay-entry/node_modules/ws ] || { echo "relay dependencies missing; run npm ci in relay-entry" >&2; exit 1; }

TMP=$(mktemp -d)
PIDS=()
cleanup() {
  local status=$?
  if [ "$status" -ne 0 ]; then
    for name in relay client client-wrong mock config; do
      echo "--- $name log ---" >&2
      cat "$TMP/$name.log" 2>/dev/null >&2 || true
    done
  fi
  for pid in "${PIDS[@]:-}"; do kill "$pid" 2>/dev/null || true; done
  rm -rf "$TMP"
  exit "$status"
}
trap cleanup EXIT

UUID="11111111-1111-4111-8111-111111111111"
WRONG_UUID="22222222-2222-4222-8222-222222222222"
CONFIG_PORT=18081
RELAY_PORT=18080
TARGET_PORT=18082
PROXY_PORT=18443
CLIENT_PORT=19090
WRONG_CLIENT_PORT=19091

openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
  -keyout "$TMP/ca-key.pem" -out "$TMP/ca.pem" -subj "/CN=free-home-line-test-ca" >/dev/null 2>&1
openssl req -newkey rsa:2048 -nodes \
  -keyout "$TMP/server-key.pem" -out "$TMP/server.csr" -subj "/CN=localhost" >/dev/null 2>&1
printf "subjectAltName=DNS:localhost,IP:127.0.0.1\n" > "$TMP/server-ext.cnf"
openssl x509 -req -days 1 -in "$TMP/server.csr" -CA "$TMP/ca.pem" -CAkey "$TMP/ca-key.pem" \
  -CAcreateserial -out "$TMP/server.pem" -extfile "$TMP/server-ext.cnf" >/dev/null 2>&1

mkdir -p "$TMP/www"
cat > "$TMP/www/config.json" <<JSON
{"lines":{"test":{"uuid":"$UUID","path":"/ws-test","ur_host":"localhost","ur_port":$PROXY_PORT}}}
JSON

make_client_config() {
  local uuid=$1 port=$2 out=$3 relay_port=${4:-$RELAY_PORT}
  cat > "$out" <<JSON
{
  "log": {"level": "warn"},
  "inbounds": [{"type": "mixed", "tag": "in", "listen": "127.0.0.1", "listen_port": $port}],
  "outbounds": [
    {"type": "vless", "tag": "proxy", "server": "127.0.0.1", "server_port": $relay_port,
     "uuid": "$uuid", "transport": {"type": "ws", "path": "/ws-test", "headers": {"Host": "localhost"}}},
    {"type": "direct", "tag": "direct"}
  ],
  "route": {"final": "proxy"}
}
JSON
}
make_client_config "$UUID" "$CLIENT_PORT" "$TMP/client.json"
make_client_config "$WRONG_UUID" "$WRONG_CLIENT_PORT" "$TMP/client-wrong.json"
"$SINGBOX_BIN" check -c "$TMP/client.json"

MOCK_CERT="$TMP/server.pem" MOCK_KEY="$TMP/server-key.pem" \
MOCK_PROXY_PORT="$PROXY_PORT" MOCK_TARGET_PORT="$TARGET_PORT" \
  node tests/mock-upstream.js >"$TMP/mock.log" 2>&1 &
PIDS+=("$!")

python3 -m http.server "$CONFIG_PORT" --bind 127.0.0.1 --directory "$TMP/www" >"$TMP/config.log" 2>&1 &
PIDS+=("$!")

PORT="$RELAY_PORT" CONFIG_URL="http://127.0.0.1:$CONFIG_PORT/config.json" \
NODE_EXTRA_CA_CERTS="$TMP/ca.pem" SELFPROBE_MS=0 SELFHEAL_MIN_UPTIME_MS=0 \
  node relay-entry/index.js >"$TMP/relay.log" 2>&1 &
PIDS+=("$!")

for _ in $(seq 1 50); do
  if curl -fsS "http://127.0.0.1:$RELAY_PORT/" >/dev/null 2>&1; then break; fi
  sleep 0.2
done
curl -fsS "http://127.0.0.1:$RELAY_PORT/" | grep -q "Personal notes service"
echo "root page: ok"

"$SINGBOX_BIN" run -c "$TMP/client.json" >"$TMP/client.log" 2>&1 &
PIDS+=("$!")
sleep 1
BODY=$(curl -fsS --noproxy '' --max-time 15 -x "http://127.0.0.1:$CLIENT_PORT" "http://127.0.0.1:$TARGET_PORT/hello")
[ "$BODY" = "free-home-line-e2e-ok" ]
echo "vless -> relay -> tls CONNECT -> target: ok"

"$SINGBOX_BIN" run -c "$TMP/client-wrong.json" >"$TMP/client-wrong.log" 2>&1 &
PIDS+=("$!")
sleep 1
if curl -fsS --noproxy '' --max-time 8 -x "http://127.0.0.1:$WRONG_CLIENT_PORT" "http://127.0.0.1:$TARGET_PORT/hello" >"$TMP/wrong-body.txt" 2>"$TMP/wrong-curl.log"; then
  echo "wrong uuid body: $(cat "$TMP/wrong-body.txt")" >&2
  echo "wrong uuid unexpectedly succeeded" >&2
  exit 1
fi
echo "wrong uuid rejected: ok"

INLINE_RELAY_PORT=18083
INLINE_CLIENT_PORT=19092
CONFIG_JSON=$(cat "$TMP/www/config.json")
make_client_config "$UUID" "$INLINE_CLIENT_PORT" "$TMP/client-inline.json" "$INLINE_RELAY_PORT"
PORT="$INLINE_RELAY_PORT" CONFIG_JSON="$CONFIG_JSON" \
NODE_EXTRA_CA_CERTS="$TMP/ca.pem" SELFPROBE_MS=0 SELFHEAL_MIN_UPTIME_MS=0 \
  node relay-entry/index.js >"$TMP/relay-inline.log" 2>&1 &
PIDS+=("$!")
"$SINGBOX_BIN" run -c "$TMP/client-inline.json" >"$TMP/client-inline.log" 2>&1 &
PIDS+=("$!")
sleep 1
BODY=$(curl -fsS --noproxy '' --max-time 15 -x "http://127.0.0.1:$INLINE_CLIENT_PORT" "http://127.0.0.1:$TARGET_PORT/hello")
[ "$BODY" = "free-home-line-e2e-ok" ]
echo "CONFIG_JSON relay mode: ok"
echo "E2E PASS"
