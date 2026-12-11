# Administration guide — daily maintenance of the V4.1 TP2 lane

Audience: whoever is on shift (human or agent). Everything below is copy-paste ready.
SSH identity: `~/.ssh/dgx_spark_ed25519`, user `owendai`.

## Service map

| Piece | Where | How to check |
|---|---|---|
| TensorFold engine (V4.1) | head `spark-de8b` (192.168.1.21), containers `dsv41-1017-exl3-tf` rank 0 + rank 1 on worker; **supervised by systemd user unit `dsv41-tensorfold.service`** (enabled, lingering) | `systemctl --user status dsv41-tensorfold`, `docker ps`, `:8888` loopback |
| Memguard watchdog | head, kit-managed (runs under the unit) | memguard log |
| V4 rollback stack | both nodes, `localllm-deepseek-pair.service` (disabled until re-enabled) | `~/bin/dspark-health` |
| codex-relay + SSH tunnel | Mac, launchd agent **`com.qingdai.dsv41-relay`** (RunAtLoad+KeepAlive) runs `~/.local/bin/dsv41-relay.sh` (copy of `scripts/codex-v41.sh`) → :18888 relay, :18890 tunnel | `launchctl print gui/$(id -u)/com.qingdai.dsv41-relay`, log `~/.local/state/dsv41-relay.log` |
| Old V4 tunnel agent | Mac, `com.qingdai.spark-tunnel` — **disabled** (plist kept for rollback) | `launchctl print-disabled` |
| DSH | Mac, provider `spark` → relay | DSH GUI |

**Never both engines at once:** V4.1 needs ≥112 GiB free per node; V4 holds ~80 GiB.

## Health check (30 seconds)

```bash
ssh -i ~/.ssh/dgx_spark_ed25519 -o IdentitiesOnly=yes owendai@192.168.1.21 '
docker ps --filter name=dsv41-1017-exl3-tf --format "{{.Names}} {{.Status}}"
curl -s -o /dev/null -w "health %{http_code}\n" http://127.0.0.1:8888/health
awk "/MemAvailable/ {printf \"mem free %.1f GiB\n\", \$2/1048576}" /proc/meminfo'
```
Expected: container `Up`, health 200, ≥2 GiB free (tight by design — see risks).

Generation probe (through the relay on the Mac, after `scripts/codex-v41.sh` is up):
```bash
curl -s http://127.0.0.1:18888/v1/models | head -c 200   # expect DeepSeek-V4.1-Flash-1017
```

## Reboot / crash / update persistence (installed 2026-12-12 02:25 AEDT)

**Nothing to re-establish by hand after a reboot** — the chain self-heals on both machines:

| Boot event | What comes back automatically |
|---|---|
| Spark reboot / update | `nfs-kernel-server` + `docker` (system, enabled) → head user manager (lingering=yes) → `dsv41-tensorfold.service` (enabled): waits for docker + worker via `wait-peer.sh` (≤20 min), then `start.sh` (PREPARE=0), then restarts on failure every 60 s (max 3 per 30 min) |
| Worker reboot | nothing local needed — the head's unit + `wait-peer.sh` cover it; rank 1 is started by the head over SSH |
| Mac reboot / update | launchd agent `com.qingdai.dsv41-relay` (RunAtLoad + KeepAlive) re-establishes tunnel + relay |
| Crash of any single piece | systemd `Restart=on-failure` (engine); launchd `KeepAlive` (relay/tunnel) |

Manual controls (head, over SSH):
```bash
systemctl --user status dsv41-tensorfold.service     # supervise state
journalctl --user -u dsv41-tensorfold.service -f     # logs
systemctl --user stop dsv41-tensorfold.service       # stop (suppresses auto-restart)
systemctl --user reset-failed dsv41-tensorfold.service && systemctl --user start dsv41-tensorfold.service
```
The unit runs `FOREGROUND=1 PREPARE=0` from the kit checkout (`~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks`);
do **not** also run `./start.sh` manually while it is enabled. Kit updates: `systemctl --user stop`,
update + prepare interactively, stop the manual server, `systemctl --user start` again.

Mac relay agent log: `~/.local/state/dsv41-relay.log`. The agent runs a **copy** of
`scripts/codex-v41.sh` at `~/.local/bin/dsv41-relay.sh` (launchd lacks Desktop/Documents
access, so the runtime copy lives in `~/.local`); after editing the repo script:
```bash
cp scripts/codex-v41.sh ~/.local/bin/dsv41-relay.sh
```

## Restart after a Spark reboot (legacy note — superseded by the table above)

Before 2026-12-12 the engine came up only by hand (`./start.sh`). It is now the
systemd user unit; keep this as fallback if the unit is ever disabled:
```bash
cd ~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks && export PATH=$HOME/.local/bin:$PATH && ./start.sh
```

## Restart on the Mac side (legacy note — superseded by the launchd agent)

```bash
./scripts/codex-v41.sh        # manual fallback; agent already holds 18888/18890 after boot
```
Codex itself: `codex --profile dsv41` (config `~/.codex/dsv41.config.toml`).

## Logs

| What | Location |
|---|---|
| Engine (rank 0) | head: `docker logs dsv41-1017-exl3-tf` (json-file, 100 MB × 3) |
| Engine (rank 1) | worker: same container name on `spark-9964` |
| Memguard | head: kit state dir `~/.local/state/dsv41-tensorfold/` |
| Download | head: `~/dsv41-download.log` (ends DONE/GUARD) |
| Preflight/dry-run evidence | this folder, `results/` |
| Relay | foreground (the terminal running `scripts/codex-v41.sh`) |

## Common failures and fixes

| Symptom | Cause | Fix |
|---|---|---|
| `start.sh` refuses: below MIN_AVAIL_GIB | V4 still running or something large on a node | stop V4 (paired helper) or free memory |
| `hf download` "file too large" | >5 GB shard without xet | re-run with xet enabled (hf_xet installed); see DEPLOY.md step 3 |
| Guard stops download | MemAvailable <4 GiB for 30 s | re-run `~/dsv41-download.sh`; it resumes |
| Relay 401 | key mismatch | re-store TensorFold key: `security add-generic-password -a "$USER" -s localllm-dsv41-api-key -w` |
| `validate.py` all 401 | validate.py sends no API key | it must run against an `API_KEY=0` server (or use toolcheck + curl with the key) — see DEPLOY.md step 7 |
| `codex-v41.sh` refuses to start | old V4 tunnel holds :18888 | The V4 tunnel is a **launchd agent** `com.qingdai.spark-tunnel` that respawns on kill — `launchctl bootout gui/$(id -u)/com.qingdai.spark-tunnel` (disabled 2026-12-12 02:03; re-enable for rollback) |
| Relay warns `upstream models: 401` | Keychain key wrong/truncated | Re-copy from head: `ssh …head 'cat ~/.local/state/dsv41-tensorfold/api-key' \| pbcopy`, then `security add-generic-password -U -a "$USER" -s localllm-dsv41-api-key -w "<key>"` and restart codex-v41.sh (the key is read at relay start) |
| Codex connects but no tools/reasoning | relay dropping fields | check relay version (`pip install -U codex-relay`); verify thinking in smoke test |
| Worker container missing | NFS mount or fabric issue | check `exportfs -v` on head, `showmount -e 10.100.24.2` on worker |
| Slow prefill / timeouts | clock ceilings diverged | `nvidia-smi -lgc 0,2200` on both; preflight compares max clocks |

## Rollback (V4.1 → V4)

```bash
ssh -i ~/.ssh/dgx_spark_ed25519 owendai@192.168.1.21 \
  'cd ~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks && ./stop.sh'
ssh -i ~/.ssh/dgx_spark_ed25519 owendai@192.168.1.21 \
  'sudo systemctl enable --now localllm-deepseek-pair.service'
# Mac: stop codex-v41.sh, then restore the V4 tunnel agent:
#   launchctl enable gui/$(id -u)/com.qingdai.spark-tunnel
#   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.qingdai.spark-tunnel.plist
~/bin/dspark-health      # expect VERDICT=HEALTHY
```
Then restore the DSH `spark` provider entry to `deepseek-v4-flash-vision-exp`
(see DEPLOY.md step 9 — the two entries are the same file, one edit).

## Housekeeping cadence

- **Weekly:** `~/bin/dspark-health` on the active stack; check `results/` disk growth
  (head ~505 GB + image; worker ~310 GB + image; >3 TB free today).
- **Per kit update:** re-pin the kit commit, re-run `preflight.sh` + `DRY_RUN=1 ./start.sh`
  before starting. Never `git pull` the kit mid-flight.
- **Per engine/quant change:** repeat the reference-run gates (validate, toolcheck,
  Codex smoke test) and append the result to `results/`.
- **Always:** after any change to this folder, commit and push
  (`git -C ~/Documents/Project/DeepSeek-v4.1-Flash push`) so the repo and local
  folder stay in sync; add the decision to `docs/ENGINEERING-NOTE.md`.

## Known limits (from the reference run, same hardware/quant class)

- 73.1 tok/s single stream; 135.8 tok/s at 4 concurrent streams; 4 streams max here.
- KV pool 1,048,576 positions shared by the 4 streams — long multi-stream jobs
  contend; drop CONTEXT to 524288 in `scripts/local.sh` if memguard trips.
- ~6.7–8.2 GiB memory left per node while serving — nothing large else may run.
- EXL3 2.9 bpw is experimental; first real coding task is the quality gate
  (no published coding numbers for this pack).
- No multi-day uptime evidence upstream yet — watch restart counts weekly.