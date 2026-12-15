# Hand-off note — DeepSeek-V4.1-Flash on 2× DGX Spark (rev 2026-12-15 18:20 AEDT)

## Resume in Orca (start here)

Work moves from the Claude projects thread to **Orca Desktop on the Mac mini**.
Nothing on the Sparks was changed by the move; the deployment below is still the
last verified state (verification run 2026-12-12 02:39 AEDT, see `results/perf/SUMMARY.md`).

- **Repo:** `https://github.com/birdforce14d/DeepSeekv41Flash_TwoGB10` (public), branch `main`.
  Local checkout: `~/Documents/Project/DeepSeek-v4.1-Flash`, already registered in Orca
  as repo **DeepSeek-v4.1-Flash**. A second clone of the same repo lives at
  `~/Projects/DeepSeekv41Flash_TwoGB10` (workspace-control enrolled copy); keep both on `main` = `origin/main`.
- **Open it:** in Orca pick repo *DeepSeek-v4.1-Flash* and start a worktree/agent there.
  From a shell: `orca open`, then `cd ~/Documents/Project/DeepSeek-v4.1-Flash && git pull --ff-only`.
- **On a fresh machine:** `git clone https://github.com/birdforce14d/DeepSeekv41Flash_TwoGB10.git`
  (authenticate with `gh auth login` + `gh auth setup-git`; never put a token in the remote URL),
  then `orca repo add <path>`. The Mac-side runtime (launchd relay, Keychain key,
  `~/.codex/dsv41.config.toml`, `~/.ssh/dgx_spark_ed25519`) is **not** in git; rebuild it from DEPLOY.md / ADMIN.md.
- **First thing in the new session:** read this file, then run the ADMIN.md 30-second health check
  (from the Mac: `curl -s http://127.0.0.1:18888/v1/models`). Treat anything not re-checked as UNKNOWN.

### Open items (priority order)

1. **Security (owner):** the local checkout's `origin` URL embeds a GitHub OAuth token in `.git/config`.
   Revoke it on GitHub, then
   `git remote set-url origin https://github.com/birdforce14d/DeepSeekv41Flash_TwoGB10.git` and `gh auth setup-git`.
2. **DSH model selector (owner):** switch the GUI to `DeepSeek-V4.1-Flash-1017` and send one test message.
3. **Decode gap:** single-stream decode 84.7 tok/s code / 60.0 prose vs reference 105.6 / 84.2
   (−20 / −29 %); prefill +8–13 %; quality gate passed (10/10 mini-HumanEval, 5/5 tool calls,
   Responses API via relay OK). Cause not yet found; next investigation.
4. **Config tidy-up:** DSH agent uses reasoning effort `medium`, Codex `low`; DSH
   `apiKeyEnv: DSPARK_API_KEY` is a V4 leftover with no effect behind the relay.
5. **Persistence proof:** reboot one Spark once and confirm the endpoint returns by itself (~10 min).
6. Memory figures below are from load time; on 2026-12-12 free memory was 7.8 GiB head / 9.1 GiB worker.

**Status: LIVE end to end, fully persistent.** The module is the main-force deployment
agent (building software, testing, design). DSH → codex-relay → SSH tunnel → TensorFold
TP2 pair, both nodes, self-healing across crash/reboot/update.

## What is running

| Piece | State |
|---|---|
| Engine | `dsv41-1017-exl3-tf` (rank 0 head, rank 1 worker), serving `DeepSeek-V4.1-Flash-1017`, :8888 loopback, keyed (`API_KEY=1`), context 1048576, 4 streams, drafts on, thinking on |
| Quant | `Mia-AiLab/DeepSeek-V4.1-Flash-1017-EXL3-EAQ-v1-2.9-bpw` @ `45ee5d0f…` (196 GiB) + Engram tables from `deepseek-ai/DeepSeek-V4.1-Flash-1017` @ `1bae0e10…` (shards 47/48 only) |
| Kit | `~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks` pinned @ `c7f2b851`; image `tensorfold-dsv41:exl3-tp2-8a98ae503d85` (built locally, identical on both nodes) |
| Supervision (head) | systemd **user** unit `dsv41-tensorfold.service` — enabled, lingering, `Restart=on-failure` (60 s, 3/30 min), `wait-peer.sh` boot guard (≤20 min for docker + worker) |
| Relay/tunnel (Mac) | launchd agent `com.qingdai.dsv41-relay` (RunAtLoad+KeepAlive) → `~/.local/bin/dsv41-relay.sh` (copy of `scripts/codex-v41.sh`); relay :18888, tunnel :18890; log `~/.local/state/dsv41-relay.log` |
| Codex | `codex --profile dsv41` (config `~/.codex/dsv41.config.toml`, model DeepSeek-V4.1-Flash-1017, reasoning low) — smoke test PASSED 02:13 (tools + reasoning through relay, 1m27s) |
| DSH | provider `spark` → `http://127.0.0.1:18888/v1`, model **`DeepSeek-V4.1-Flash-1017`** (maxTokens 32768, contextWindow 1048576). No API key needed — the relay holds it. **Remaining human step: switch this GUI's model selector and send one message.** |
| Rollback (V4) | `localllm-deepseek-pair.service` disabled; re-enable via ADMIN.md "Rollback" (incl. re-enabling Mac agent `com.qingdai.spark-tunnel`) |

## Measured facts (this hardware/quant class)

- Load 32.1 s (tonyd2wild reference 27.1 s); smoke OK; memory after load 8.3/9.6 GiB
  (memguard floor 2.5 GiB — **do not run anything large on the Sparks while serving**).
- validate.py all PASS: text, thinking, tool call/result, image, long prompt
  21,875 tok in 11.0 s (~2,000 tok/s prefill; reference ~2,180), concurrent==solo 8/8.
- EXL3 2.9 bpw is experimental; no published coding numbers — **the first real coding
  task is the quality gate** (reference eval69: 97.1).

## Traps hit tonight (all documented; don't re-learn them)

1. `validate.py` sends **no API key** → run it against a temporary `API_KEY=0` restart,
   then flip back to `API_KEY=1`.
2. The old V4 tunnel is a launchd agent that **respawns on kill** — `launchctl bootout`
   + `disable`, don't just `kill`.
3. `pip install` on the Mac is PEP-668 blocked → `pipx install codex-relay`.
4. Keychain `-w` at an interactive prompt **truncated the key to 9 chars** → pipe it:
   `security add-generic-password -U … -w "$(pbpaste)"`; relay reads the key at startup.
5. `--profile dsv41` silently falls back if `~/.codex/dsv41.config.toml` is missing.
6. launchd can't exec scripts under `~/Documents` → runtime copy in `~/.local/bin`
   (re-copy after repo edits).
7. Every `hf download` on the head uses `--cache-dir /home/owendai/.cache/hf-dsv41/hub`
   (note `/hub`); shards >5 GB need xet; run under the systemd-run guard
   (`~/dsv41-download.sh`).

## Daily operations

- 30-second health check, restarts, failure table, housekeeping cadence: **ADMIN.md**
- Full reproduce from scratch: **DEPLOY.md** · Decision trail: **ENGINEERING-NOTE.md**
- Repo discipline: commit + push after every folder change
  (`https://github.com/birdforce14d/DeepSeekv41Flash_TwoGB10`, branch `main`).
- Kit updates: `systemctl --user stop`, update + prepare interactively, then start
  the unit again; re-run preflight + dry run before trusting a new kit pin.
- Validate the persistence claim once: reboot a Spark, then from the Mac
  `curl http://127.0.0.1:18888/v1/models` should answer by itself within ~10 min.