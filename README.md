# DeepSeek V4.1 Flash 1017 on 2x DGX Spark (TensorFold TP2)

Upgrade plan for the existing two-node GB10 cluster (head `spark-de8b`
192.168.1.21 / fabric 10.100.24.2, worker `spark-9964` 192.168.1.22 / fabric
10.100.24.1). The current V4 Flash Vision-Exp vLLM stack in
`~/DeepSeek-v4-Flash-DSpark-2x-DGX-Spark` stays installed as the rollback.

**Docs:** [Engineering note](docs/ENGINEERING-NOTE.md) (decisions, trail, findings) ·
[Deployment guide](docs/DEPLOY.md) (reproduce from scratch) ·
[Admin guide](docs/ADMIN.md) (daily maintenance).
This folder syncs with https://github.com/birdforce14d/DeepSeekv41Flash_TwoGB10
(commit and push after every change; see ADMIN.md housekeeping).

## Decision (2026-12-11, Owen)

| Item | Choice | Why |
|---|---|---|
| Checkpoint | `deepseek-ai/DeepSeek-V4.1-Flash-1017` (Engram tables @ `1bae0e10`) | 1017 improves coding/agentic results and shortens outputs vs 0909 |
| Quant | `Mia-AiLab/DeepSeek-V4.1-Flash-1017-EXL3-EAQ-v1-2.9-bpw` @ `45ee5d0f` (kit default, pinned 2026-12-11) (~196 GiB, ~105 GiB/node) | Full FP8/MXFP4 (~476 GiB) and NVFP4 (~400 GiB) do not fit 2x128 GB |
| Engine | TensorFold native TP2, MiaAI-Lab kit @ `c7f2b851`, engine `TF_REF` `fbbc9713` (kit moved on from `629c524`) | ~73-97 tok/s single stream, ~2k tok/s prefill, 1M context, tool eval 97.1 |
| Codex bridge | `codex-relay` on the Mac (Responses API -> Chat Completions) | TensorFold serves only `/v1/chat/completions`; Codex uses `wire_api = "responses"` |

Kit: https://github.com/MiaAI-Lab/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks @ `c7f2b85100f0a7b099c92a4e21825e30d93c9c51`
(cloned on the head at `~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks`).

No published image for these pins (`GHCR_IMAGE` has none yet): `prepare.sh` builds
`tensorfold-dsv41:exl3-tp2-<hash>` locally at cutover, after V4 is stopped (the build needs the memory).

## Topology after switchover

```
Codex (Mac) --responses--> codex-relay 127.0.0.1:18888 (Mac)
            --chat-->      SSH tunnel 127.0.0.1:18890 (Mac) -> head 127.0.0.1:8888
                           TensorFold rank 0 (head) <-RoCE GID 3-> rank 1 (worker)
```

The engine binds head loopback only (`HOST=127.0.0.1`) with `API_KEY=1`.
Codex's `base_url` stays `http://127.0.0.1:18888/v1`.

## Steps and owners

| # | Step | Owner | Touches V4 service? |
|---|---|---|---|
| 1 | `scripts/preflight.sh` read-only check of both nodes | AGENT | no |
| 2 | Clone kit on head at pinned commit, write `scripts/local.sh` from `config/local.sh` | AGENT | no |
| 3 | Pre-download checkpoint + Engram tables to local disk on both nodes (`hf download`, pinned revisions) | AGENT | no (disk + network only) |
| 4 | `DRY_RUN=1 ./start.sh` and review the plan | AGENT | no |
| 5 | Disable paired boot persistence, run V4 paired stop helper | HUMAN | **yes: V4 goes down** |
| 6 | `./start.sh`, require `is now LIVE!`, both ranks healthy, memguard running | AGENT/HUMAN | - |
| 7 | `tools/validate.py`, `tools/toolcheck.py`, authenticated streamed generation | AGENT | - |
| 8 | `scripts/codex-v41.sh` on the Mac, Codex smoke task in a scratch repo | HUMAN | - |
| 9 | Rollback drill documented: `./stop.sh` then V4 `start-deepseek-v4-flash-dspark.sh` | HUMAN | - |

V4 and V4.1 cannot run together: the kit refuses to start below
`MIN_AVAIL_GIB=112` per Spark.

## Model cache and NFS export

`HF_CACHE=/home/owendai/.cache/hf-dsv41` (set in `config/local.sh` and the kit's `scripts/local.sh`).
`~/.cache/huggingface/hub` on the head is root-owned (created by the V4 vLLM containers), so V4.1 uses its
own user-owned cache and V4's cache is left untouched. The kit's `NFS_PATH` follows `HF_CACHE`, so the head's
export line (HUMAN, sudo, before cutover) must be:

```
/home/owendai/.cache/hf-dsv41 10.100.24.1(ro,no_subtree_check,all_squash,anonuid=1000,anongid=1000)
```

(`all_squash` + anonuid/anongid are required: the head's `~` is `drwxr-x---` and
`~/.cache` is `drwx------`, so the worker cannot traverse them otherwise.)

then `sudo exportfs -ra` (and `sudo apt install nfs-kernel-server` first; nfs-server is inactive today).

## Disk needed

Head ~505 GB + ~25 GB image; worker ~310 GB + image. `preflight.sh` checks this.

## Known risks

- EXL3 2.9 bpw quant is labelled experimental; no published coding-quality numbers.
- ~7 GiB free per node at load; nothing else large may run on the Sparks.
- No multi-day uptime evidence from upstream.
- GPU clock ceilings must match on both nodes (`nvidia-smi -lgc 0,2200`).
- Thinking output must reach Codex through the relay; check in step 8.

## Hand-off (updated 2026-12-12 00:35 AEDT)

### Current state (updated 2026-12-12 02:15 AEDT) — **V4.1 LIVE, Codex bridge PASSED, DSH renamed**
- **Cutover done.** V4 stopped + persistence disabled; engine `dsv41-1017-exl3-tf`
  serving `DeepSeek-V4.1-Flash-1017` on head :8888 (keyed, `API_KEY=1`), load 32.1 s,
  memory after load 8.3 GiB head / 9.6 GiB worker, memguard floor 2.5 GiB.
- **validate.py: all passed** (text, thinking, tool call, tool result, image,
  long prompt 21,875 tokens in 11.0 s ≈ 2,000 tok/s prefill, concurrent == solo 8/8).
  Note: validate.py sends no key, so it ran against a temporary `API_KEY=0` restart;
  key is back on and verified (keyed `/v1/models` + toolcheck OK).
- **Codex smoke test PASSED 02:13**: status bar DeepSeek-V4.1-Flash-1017 (reasoning low);
  file-write + shell-run tool calls and the reasoning answer all correct through
  relay → tunnel → TP2 in 1m27s. **The main-force deployment path is live end to end.**
- **DSH `spark` provider renamed** to `DeepSeek-V4.1-Flash-1017` (maxTokens 32768).
  Correction 7 verified empirically: `DSPARK_API_KEY` is empty and the relay accepts
  keyless Responses calls — **no key change was needed**. Remaining: switch this
  GUI's model selector to the new entry and confirm a reply.

### Prior state (2026-12-12 00:35)
- **Downloads COMPLETE on head.** Checkpoint: 64/64 files (196 GiB). Engram tables:
  both shards 47/48 verified (sha256 `76a05106…` / `9dc51433…`) in
  `~/.cache/hf-dsv41/hub/models--deepseek-ai--DeepSeek-V4.1-Flash-1017/snapshots/1bae0e10…`.
  Cache total 393 GiB, clean layout (`hub/` + `xet/` only; stray wrong-path dirs removed).
  Head disk: 2.7 TB free. Head MemAvailable ~9 GiB (V4 serving).
- Two download findings recorded in [docs/ENGINEERING-NOTE.md](docs/ENGINEERING-NOTE.md):
  engram shards >5 GB need xet; `--cache-dir` must be `$HF_CACHE/hub`.
- V4 Flash Vision-Exp still serving, HEALTHY, untouched; boot persistence unit still enabled.
- Head: hf CLI (huggingface_hub 2.7.0) in ~/.local/bin (not on default PATH). Kit at ~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks @ c7f2b85100f0a7b099c92a4e21825e30d93c9c51; scripts/local.sh (mode 600) = this folder's config/local.sh with MODEL_REVISION=45ee5d0fd106c94a3d77f721e09cbb2f50e5a16b, HF_CACHE=/home/owendai/.cache/hf-dsv41, HOST=127.0.0.1, PORT=8888, API_KEY=1.
- `DRY_RUN=1 ./start.sh` passed (results/dryrun.log): both rails rocep1s0f1,roceP2p1s0f1, GID 3, rendezvous 10.100.24.2:29620, 0 warnings.
- ~/.cache/huggingface/hub is root-owned (V4 containers); don't write there.
- No published engine image: prepare.sh builds it on nvcr pytorch 26.07 and needs V4 stopped (MIN_AVAIL_GIB 112).
- Repo: https://github.com/birdforce14d/DeepSeekv41Flash_TwoGB10 (main, synced).
- Mac host crashed 2026-12-12 ~00:10 AEDT; head unaffected (download ran on head via nohup).

### Next steps (remaining work; reviewed against live state 2026-12-12 00:40 AEDT)
1. ~~[HUMAN, sudo, head] NFS export~~ **DONE 01:00** (all_squash line active, worker sees it).
2. ~~Stop + disable V4~~ **DONE 01:00** (`inactive`).
3. ~~Start engine + validate~~ **DONE 01:50** — LIVE, validate.py all passed
   (keyless pass), key back on, toolcheck OK. See "Current state" above.
4. Mac — Codex bridge (after the server is up; the key file only exists then):
   close the old V4 tunnel that holds port 18888 (ssh pid from `lsof -nP -iTCP:18888 -sTCP:LISTEN`),
   `brew install pipx && pipx install codex-relay` (plain `pip install` is blocked by PEP 668),
   `security add-generic-password -U -a "$USER" -s localllm-dsv41-api-key -w "<key>"` with the key
   copied from the head's `~/.local/state/dsv41-tensorfold/api-key`
   (pipe via pbcopy/pbpaste; a truncated paste gave a 9-char key → relay 401, fixed 02:05 AEDT),
   `cp config/codex-dsv41.config.toml.example ~/.codex/dsv41.config.toml` (from this folder),
   `./scripts/codex-v41.sh`, then `codex --profile dsv41` smoke test (tool calls + reasoning through the relay).
5. DSH: test the `spark` provider against the relay **before** changing anything — the relay
   holds the TensorFold key, so DSH's `DSPARK_API_KEY` may not matter. Only if the model
   name must change: `spark` provider model → `DeepSeek-V4.1-Flash-1017`, contextWindow
   1048576, baseURL unchanged (`127.0.0.1:18888/v1`).
6. Rollback: kit `./stop.sh`, then V4 `sudo systemctl enable --now localllm-deepseek-pair.service`
   (or `start-deepseek-v4-flash-dspark.sh`), reopen the V4 tunnel on 18888, run ~/bin/dspark-health.

### Corrections from Owen's review (2026-12-12)
- Checkpoint is **196 GiB** (du shows 203G with block overhead).
- `~/dsv41-download.log` still ends with the old engram failure line; the successful
  engram run is `~/dsv41-engram-fix.log` (ends `ENGRAM-HUB-DONE rc=0`).
- The 8 leftover `.incomplete` files (7.25 GB) on the head were deleted 00:42 AEDT;
  cache is clean `hub/` + `xet/` only.
