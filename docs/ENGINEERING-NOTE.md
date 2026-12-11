# Engineering note — DeepSeek V4.1 Flash 1017 on 2× DGX Spark (TensorFold TP2)

Trail record: how this deployment was decided, what was tried, what worked, and what to
watch. Companion docs: [DEPLOY.md](DEPLOY.md) (reproduce from scratch),
[ADMIN.md](ADMIN.md) (daily maintenance).

## Purpose

This cluster is the **main force as deployment agent** for the workspace: building
software, testing, and design. V4.1 Flash 1017 replaces V4 Flash Vision-Exp as the
serving model behind Codex, DSH, and any agent work on the Sparks.

## Decision trail (2026-12-11)

1. **Candidate quants were compared before settling** (all on HF, measured by shard sums):
   - `unsloth/DeepSeek-V4.1-Flash-1017-GGUF`: UD-IQ1_S 233 GB, UD-IQ1_M 250.4 GB,
     UD-Q2_K_XL 334.8 GB … — every byte resident (engram table embedded), needs the
     Unsloth llama.cpp fork (deepseek41 not upstream). Rejected for the cluster path:
     no validated multi-node TP story, 233 GB resident leaves thin KV headroom.
   - `ISTA-DASLab/DeepSeek-V4.1-Flash-1017-GSQ-RCO-GGUF` (+ `-Coder-`): engram table
     stays on disk (memory-mapped), backbone 72.1–155.2 GB. Coder is expert-pruned for
     code/agentic (LCB v6 88.57, SWE-bench 77.0). Kept as the fallback/second lane.
   - **Chosen:** `Mia-AiLab/DeepSeek-V4.1-Flash-1017-EXL3-EAQ-v1-2.9-bpw` @ `45ee5d0f`
     (~196 GiB, ~105 GiB/node) served by **TensorFold native TP2** via the MiaAI-Lab kit
     @ `c7f2b851`. Chosen because it is the kit-validated path with published evidence:
     reference run `tonyd2wild/DeepSeek-V4.1-Flash-TP2-and-TP4-DGX-Sparks`
     `runs/2026-10-18-1017-tensorfold-tp2` — 73.1 tok/s C1, 106/135.8 tok/s C2/C4,
     27.1 s load, 1M-token needle found, 69-scenario eval 97.1, tool eval 97.1.
2. **Pins (all fixed 2026-12-11):** checkpoint `45ee5d0f`, Engram tables
   `deepseek-ai/DeepSeek-V4.1-Flash-1017` @ `1bae0e10`, kit `c7f2b851`,
   engine `TF_REF fbbc9713`, container `nvcr.io/nvidia/pytorch:26.07` (built locally —
   no published image at these pins; build happens at cutover after V4 stops).
3. **Topology:** rank 0 head `spark-de8b` (192.168.1.21 / fabric 10.100.24.2),
   rank 1 worker `spark-9964` (192.168.1.22 / fabric 10.100.24.1), dual 200G RoCE rails
   `rocep1s0f1` + `roceP2p1s0f1`, GID index 3. Engine binds head loopback :8888 with
   API key; Mac reaches it through codex-relay (:18888, Responses→Chat) + SSH tunnel
   (:18890).
4. **Rollback stays hot:** V4 vLLM stack (`~/DeepSeek-v4-Flash-DSpark-2x-DGX-Spark`,
   unit `localllm-deepseek-pair.service`) untouched until the user picks cutover time.
   V4 and V4.1 cannot run together (kit gate `MIN_AVAIL_GIB=112` per Spark).

## What was done (timeline, 2026-12-11 UTC)

| Time | Event |
|---|---|
| 11:09–11:12 | Preflight runs; first FAIL (`hf cli` missing) resolved by installing `huggingface_hub` 2.7.0 (`~/.local/bin/hf`, not on default PATH). Final state: both nodes healthy, drivers 580.173.02 matched, both RoCE rails ACTIVE 200G, >3 TB free per node. |
| ~11:15 | Kit cloned on head @ `c7f2b851`; `scripts/local.sh` written from this folder's `config/local.sh` (mode 600, pinned revision). |
| ~11:19 | `DRY_RUN=1 ./start.sh` passed (0 warnings; see `results/dryrun.log`). Download started via `~/dsv41-download.sh` (xet off, 2 workers, 1.5 GB systemd scope, guard pauses when MemAvailable < 4 GiB for 30 s; resumable). |
| 22:24 | Hand-off note written (README "Hand-off" section). Download at 39/414 GB. |
| ~22:35 | **Checkpoint download COMPLETE** (64/64 files, ~35 min wall, ~203 GB in `~/.cache/hf-dsv41`). |
| ~22:35 | **Engram download FAILED** — see next section. |
| 23:14–23:45 | Engram re-run with xet on the head (Owen, manually): 102 GB at ~73 MB/s, reported "complete" — but see the next finding. |
| 23:47 | **Cache-layout bug found and fix started**: shard 47 missing. Re-download of both shards into `HF_CACHE/hub` running (`~/dsv41-engram-fix.log`, ends `ENGRAM-HUB-DONE`). |
| 00:10 | Mac host crashed (Spark unaffected — download ran head-side via nohup; both shards survived at ~71%). |
| 00:29 | **Engram fix COMPLETE rc=0**: both shards in `HF_CACHE/hub`, shard 47 sha256 `76a05106…` verified. Stray wrong-path dirs (~95 GB) removed; cache = 393 GiB clean (`hub/` + `xet/`). Head disk 2.7 TB free. |
| 00:40 | **Owen's review of the hand-off note** (verified against head + Mac, nothing changed): 8 corrections folded into README/DEPLOY/ADMIN — validate.py sends no key (start with `API_KEY=0` first); the old V4 tunnel holds Mac :18888 (close it before codex-v41.sh); `pipx install codex-relay` not plain pip (PEP 668); Keychain step only after the first start generates the key file; V4 stop via `systemctl stop` + disable; NFS export needs `all_squash,anonuid=1000,anongid=1000` (`~` is `drwxr-x---`, `~/.cache` is `drwx------`); DSH key change is test-first (relay holds the key); checkpoint is 196 GiB; successful engram run logged in `~/dsv41-engram-fix.log`. The 8 leftover `.incomplete` files (7.25 GB) deleted 00:42. |
| 01:00–01:50 | **Cutover executed.** NFS export confirmed (with all_squash); V4 stopped + disabled; `./start.sh`: image built locally in 265 s (Zig engine + inputs, sm_121), copied to worker, rank caches built, both 106 GB weight files written, worker Engram copied over NFS. **LIVE in 38 s total; engine load 32.1 s** (reference 27.1 s). Memory after load 8.3/9.6 GiB. Smoke test OK. |
| 01:52 | **Validation passed.** validate.py (keyless restart): all 7 checks PASS — text, thinking (reasoning_content works), tool call + result, image, long prompt 21,875 tok in 11.0 s (~2,000 tok/s prefill, reference ~2,180), concurrent==solo 8/8. Key back on: keyed `/v1/models` + toolcheck OK. **API_KEY=0/1 flip-and-restart is the documented way to run validate.py against a keyed server.** |
| 02:03 | **Mac bridge up.** Two traps fixed: (1) the V4 tunnel is a launchd agent (`com.qingdai.spark-tunnel`) that respawns on kill — booted out + disabled (plist kept for rollback); (2) Keychain key was truncated to 9 chars at the prompt → relay 401; rewrote with `security add-generic-password -U … -w "<key>"` (49 chars, verified). codex-relay 0.6.1 via pipx; `upstream models: DeepSeek-V4.1-Flash-1017` clean. |
| 02:11 | **Codex profile installed**: `~/.codex/dsv41.config.toml` was missing (the `cp` step) → `--profile dsv41` silently fell back to gpt-6.2-astra. codex 0.177.1 layers `$CODEX_HOME/<name>.config.toml`. |
| 02:13 | **Codex smoke test PASSED**: status bar shows DeepSeek-V4.1-Flash-1017 (reasoning low); task "create hello.py + run it + one-sentence reasoning question" completed in 1m27s — file write, shell run, and answer all correct through relay → tunnel → TP2. **Main-force deployment path is live end to end.** |
| 02:15 | **DSH wiring done.** Correction 7 verified: `DSPARK_API_KEY` empty + keyless Responses call through relay succeeded (reasoning summary returned) → no key change needed. `spark` provider model renamed to `DeepSeek-V4.1-Flash-1017` (maxTokens 32768, contextWindow 1048576, reasoning low). Final gate: switch the GUI model selector. |
| 02:25 | **Persistence installed (Owen: "no need to re-establish the connection after crash/reboot/update").** Head: kit's systemd user unit `dsv41-tensorfold.service` (FOREGROUND=1 PREPARE=0, Restart=on-failure 60 s, burst 3/30 min) + `loginctl enable-linger` + custom `wait-peer.sh` ExecStartPre (waits ≤20 min for docker + worker). Mac: launchd agent `com.qingdai.dsv41-relay` (RunAtLoad+KeepAlive) runs a `~/.local/bin/dsv41-relay.sh` copy of codex-v41.sh — launchd couldn't exec from Documents (Operation not permitted), so the runtime copy lives in `~/.local` (re-copy after repo edits). End-to-end verified: relay→tunnel→engine returned reasoning+message. |

## Finding 1: engram shards need xet (resolved)

`~/dsv41-download.sh` sets `HF_HUB_DISABLE_XET=1` (deliberate: xet had driven head
MemAvailable to 2.2 GiB while V4 served). The engram step downloads shards
47/48 of the base checkpoint (~101.5 GB each) — over the 5 GB regular-download cap —
so huggingface_hub 2.7.0 refused: *"file is too large … install hf_xet"*.
`hf_xet` 1.8.2 was already installed on the head; re-running with xet on fixed the
transfer itself (102 GB in ~30 min, guard never tripped — V4's ~9 GiB free was enough).

## Finding 2: `--cache-dir` must be `$HF_CACHE/hub`, not `$HF_CACHE` (resolved 23:47)

The manual re-run used `--cache-dir /home/owendai/.cache/hf-dsv41` (no `/hub`).
The kit's `prepare.sh` downloads the engram with `--cache-dir "$HF_CACHE/hub"` and
verifies both shards by sha256 there (`76a05106…` shard 47, `9dc51433…` shard 48).
The stray top-level cache got **only shard 48**; shard 47 never landed, and the
snapshot had a dangling link. Fix: re-download both shards with
`--cache-dir /home/owendai/.cache/hf-dsv41/hub` (shared-blob dedup makes shard 48
instant). **Rule: every `hf download` in this setup uses `$HF_CACHE/hub` as
`--cache-dir`** — the hand-off script already does; the manual retry must too.

## Lessons / risks observed

- **Memory is the binding constraint everywhere.** V4 serving leaves ~7–9 GiB free per
  node; the kit needs ≥112 GiB free; the image build needs that too. Nothing large runs
  on the Sparks at cutover except the engine.
- **Unauthenticated HF downloads** are slower and rate-limited; set `HF_TOKEN` if it
  recurs (warning in the log).
- **EXL3 2.9 bpw is experimental** — no published coding-quality numbers for this pack
  (the tonyd2wild run gives capability evals: 97.1/69-scenario, but not a coding
  benchmark per se). First real coding task after cutover is the quality gate.
- **Clock ceilings must match** on both nodes (`nvidia-smi -lgc 0,2200`); preflight
  checks `clocks.max.graphics` equality (both 3003 MHz today).
- **Thinking output must reach Codex through the relay** — verify in the smoke test.
- The kit moved on from engine ref `629c524` to `fbbc9713`; the local pin is `c7f2b851`.
  Do not `git pull` the kit without re-running preflight + dry run.

## References

- Kit: https://github.com/MiaAI-Lab/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks @ `c7f2b851`
- Reference run (evidence base): https://github.com/tonyd2wild/DeepSeek-V4.1-Flash-TP2-and-TP4-DGX-Sparks
  `runs/2026-10-18-1017-tensorfold-tp2/README.md`
- Weights: https://huggingface.co/Mia-AiLab/DeepSeek-V4.1-Flash-1017-EXL3-EAQ-v1-2.9-bpw @ `45ee5d0f`
- Engram tables: https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1017 @ `1bae0e10` (shards 47/48)
- Quant candidates compared: `unsloth/DeepSeek-V4.1-Flash-1017-GGUF`,
  `ISTA-DASLab/DeepSeek-V4.1-Flash-1017-GSQ-RCO-GGUF` (+ Coder variant)