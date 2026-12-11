#!/usr/bin/env bash
# Mac side: tunnel to the TensorFold chat API and run codex-relay so Codex (wire_api="responses")
# keeps using http://127.0.0.1:18888/v1. Leave attached; Ctrl-C stops both.
# Needs: pipx install codex-relay ; the V4.1 key stored once in Keychain:
#   security add-generic-password -a "$USER" -s localllm-dsv41-api-key -w   (type the key at the prompt)
set -euo pipefail
identity_file="${DGX_IDENTITY_FILE:-$HOME/.ssh/dgx_spark_ed25519}"
user="${DGX_USER:-owendai}"; head="${DGX_HEAD_HOST:-192.168.1.21}"
tunnel_port="${TUNNEL_PORT:-18890}"; relay_port="${RELAY_PORT:-18888}"
keychain_service="${DSV41_KEYCHAIN_SERVICE:-localllm-dsv41-api-key}"

for p in "$tunnel_port" "$relay_port"; do
  if lsof -nP -iTCP:"$p" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $p already has a listener (old V4 tunnel?). Stop it first; not starting a duplicate." >&2; exit 1
  fi
done
command -v codex-relay >/dev/null || { echo "codex-relay not installed: pipx install codex-relay" >&2; exit 1; }

ssh -N -i "$identity_file" -o IdentitiesOnly=yes -o BatchMode=yes -o ExitOnForwardFailure=yes \
  -L "127.0.0.1:$tunnel_port:127.0.0.1:8888" "$user@$head" &
tunnel_pid=$!
trap 'kill "$tunnel_pid" 2>/dev/null || true' EXIT INT TERM
sleep 2; kill -0 "$tunnel_pid" || { echo "tunnel failed" >&2; exit 1; }

# Key goes only into the relay's environment, never the parent shell or argv.
CODEX_RELAY_API_KEY="$(security find-generic-password -a "$USER" -s "$keychain_service" -w)" \
CODEX_RELAY_UPSTREAM="http://127.0.0.1:$tunnel_port/v1" \
CODEX_RELAY_PORT="$relay_port" \
  codex-relay
