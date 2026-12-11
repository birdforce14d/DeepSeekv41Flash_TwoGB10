#!/usr/bin/env bash
# Read-only preflight for the V4.1 Flash TensorFold TP2 upgrade. Run on the Mac.
# Changes nothing on either node. Prints PASS/FAIL lines and PRECONDITIONS=pass|fail.
set -uo pipefail

identity_file="${DGX_IDENTITY_FILE:-$HOME/.ssh/dgx_spark_ed25519}"
user="${DGX_USER:-owendai}"
head="${DGX_HEAD_HOST:-192.168.1.21}"
worker="${DGX_WORKER_HOST:-192.168.1.22}"
need_head_gb="${NEED_HEAD_GB:-560}"
need_worker_gb="${NEED_WORKER_GB:-360}"
ssh_opts=(-i "$identity_file" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10)
fails=0

pass() { printf 'PASS  %-28s %s\n' "$1" "$2"; }
fail() { printf 'FAIL  %-28s %s\n' "$1" "$2"; fails=$((fails+1)); }
info() { printf 'INFO  %-28s %s\n' "$1" "$2"; }

remote_probe='
printf "host=%s\n" "$(hostname)"
printf "kernel=%s\n" "$(uname -r)"
printf "driver=%s\n" "$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1)"
printf "gpu_clock_max=%s\n" "$(nvidia-smi --query-gpu=clocks.max.graphics --format=csv,noheader,nounits 2>/dev/null | head -1)"
printf "mem_avail_gib=%s\n" "$(awk "/MemAvailable/ {printf \"%.1f\", \$2/1048576}" /proc/meminfo)"
mkdir_target="$HOME/.cache"
printf "disk_free_gb=%s\n" "$(df -BG --output=avail "$mkdir_target" | tail -1 | tr -dc 0-9)"
printf "docker=%s\n" "$(docker version --format "{{.Server.Version}}" 2>/dev/null)"
printf "nvidia_ctk=%s\n" "$(command -v nvidia-ctk || echo missing)"
printf "gpu_containers=%s\n" "$(for c in $(docker ps -q 2>/dev/null); do docker inspect --format "{{json .HostConfig.DeviceRequests}}" "$c" 2>/dev/null; done | grep -c "\"gpu\"")"
printf "containers=%s\n" "$(docker ps --format "{{.Names}}:{{.Status}}" 2>/dev/null | tr "\n" " ")"
printf "roce_active=%s\n" "$(for d in /sys/class/infiniband/*/ports/1; do s=$(cat $d/state 2>/dev/null); r=$(cat $d/rate 2>/dev/null); echo "$(basename $(dirname $(dirname $d))):${s##* }:${r%% *}"; done | tr "\n" " ")"
printf "listen_8888=%s\n" "$(ss -ltnH 2>/dev/null | awk "\$4 ~ /:8888\$/ {print \$4}" | tr "\n" " ")"
printf "hf_cli=%s\n" "$(command -v hf || command -v huggingface-cli || { [ -x "$HOME/.local/bin/hf" ] && echo "$HOME/.local/bin/hf"; } || echo missing)"
printf "persistence_unit=%s\n" "$(systemctl is-enabled localllm-deepseek-pair.service 2>/dev/null || echo absent)"
printf "display_target=%s\n" "$(systemctl get-default 2>/dev/null)"
'

tmpdir=$(mktemp -d "${TMPDIR:-/tmp}/preflight.XXXXXX") || exit 1
trap 'rm -rf "$tmpdir"' EXIT
# bash 3.2 compatible (macOS /bin/bash): one key=value file per node, read with grep/cut.
get() { grep -m1 "^$2=" "$tmpdir/$1" 2>/dev/null | cut -d= -f2-; } # $1=H|W $2=key

read_node() { # $1=H|W $2=host
  local rc
  ssh "${ssh_opts[@]}" "$user@$2" "bash -s" <<<"$remote_probe" >"$tmpdir/$1" 2>&1; rc=$?
  if [[ $rc -ne 0 ]]; then fail "ssh $2" "exit $rc"; : >"$tmpdir/$1"; return 1; fi
  pass "ssh $2" "reachable"
}

printf 'V4.1 FLASH PREFLIGHT  %s\n\n' "$(date -u +%FT%TZ)"
read_node H "$head" || true
read_node W "$worker" || true

for role in H W; do
  name=$(get $role host)
  [[ -z "$name" ]] && continue
  if [[ $role == H ]]; then need=$need_head_gb; else need=$need_worker_gb; fi
  info "$name kernel/driver" "$(get $role kernel) / $(get $role driver)"
  disk=$(get $role disk_free_gb)
  [[ "${disk:-0}" -ge "$need" ]] && pass "$name disk free" "$disk GB >= $need GB" \
    || fail "$name disk free" "${disk:-?} GB < $need GB needed"
  dv=$(get $role docker)
  [[ -n "$dv" ]] && pass "$name docker" "$dv" || fail "$name docker" "unreachable"
  ctk=$(get $role nvidia_ctk); gpuc=$(get $role gpu_containers)
  if [[ -n "$ctk" && "$ctk" != missing ]] || [[ "${gpuc:-0}" -ge 1 ]]; then
    pass "$name nvidia container gpu" "ctk=${ctk:-?} gpu_containers=${gpuc:-0}"
  else
    fail "$name nvidia container gpu" "no nvidia-ctk and no running container with a GPU request"
  fi
  roce=$(get $role roce_active)
  roce_ok=$(grep -o 'ACTIVE:200' <<<"$roce" | wc -l | tr -d ' ')
  [[ "$roce_ok" -ge 2 ]] && pass "$name RoCE" "$roce" || fail "$name RoCE" "${roce:-none}"
  info "$name mem available" "$(get $role mem_avail_gib) GiB (V4 running uses ~80 GiB; kit needs >=109 GiB free to start)"
  info "$name gpu max clock" "$(get $role gpu_clock_max) MHz"
  c=$(get $role containers); info "$name containers" "${c:-none}"
  info "$name boot target" "$(get $role display_target)"
  if [[ $role == H ]]; then
    info "$name persistence unit" "$(get H persistence_unit)"
    l=$(get H listen_8888); info "$name listen :8888" "${l:-none}"
    hf=$(get H hf_cli)
    [[ -n "$hf" && "$hf" != missing ]] && pass "$name hf cli" "$hf" || fail "$name hf cli" "missing (pip install -U huggingface_hub)"
  fi
done

hd=$(get H driver); wd=$(get W driver); hc=$(get H gpu_clock_max); wc_=$(get W gpu_clock_max)
if [[ -n "$hd" && "$hd" == "$wd" ]]; then pass "driver match" "$hd"; else fail "driver match" "${hd:-?} vs ${wd:-?}"; fi
if [[ -n "$hc" && "$hc" == "$wc_" ]]; then pass "gpu clock match" "$hc"; else info "gpu clock match" "differ: ${hc:-?} vs ${wc_:-?} (kit wants equal ceilings)"; fi

printf '\nFAILURES=%s\n' "$fails"
[[ $fails -eq 0 ]] && echo PRECONDITIONS=pass || echo PRECONDITIONS=fail
exit $(( fails > 0 ))
