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
/home/owendai/.cache/hf-dsv41 10.100.24.1(ro,no_subtree_check)
```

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

### Current state
- **Downloads COMPLETE on head.** Checkpoint: 64/64 files (~203 GiB). Engram tables:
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

### Next steps (all remaining work)
1. [HUMAN, sudo, head] NFS export + persistence off:
   `sudo apt install -y nfs-kernel-server`;
   `echo "/home/owendai/.cache/hf-dsv41 10.100.24.1(ro,no_subtree_check)" | sudo tee -a /etc/exports`;
   `sudo exportfs -ra && sudo exportfs -v`;
   `sudo systemctl disable localllm-deepseek-pair.service`.
2. [HUMAN go-ahead] Stop V4 with the paired helper only:
   `cd ~/DeepSeek-v4-Flash-DSpark-2x-DGX-Spark && /usr/bin/env bash ./stop-deepseek-v4-flash-dspark.sh </dev/null`;
   confirm container absent on both ranks and :8888 clear.
3. In the kit (PATH=$HOME/.local/bin:$PATH): `./start.sh` (runs prepare.sh: image build,
   kernel kit, rank-0 weight file, NFS volume, worker Engram + rank-1 weight file —
   the weight/engram copies to the worker come from the NFS volume, no re-download).
   Require "is now LIVE! on port 8888"; check both containers dsv41-1017-exl3-tf and memguard log.
4. Validate: `python3 tools/validate.py http://127.0.0.1:8888 --model DeepSeek-V4.1-Flash-1017`
   and `API_URL=http://127.0.0.1:8888 python3 tools/toolcheck.py` (key from
   ~/.local/state/dsv41-tensorfold/api-key; never print it).
5. Mac: store key in Keychain service `localllm-dsv41-api-key`, `pip install codex-relay`,
   run scripts/codex-v41.sh, install config/codex-dsv41.config.toml.example as
   ~/.codex/dsv41.config.toml, smoke-test Codex in a scratch repo (check tool calls and
   reasoning pass through the relay).
6. DSH: point the `spark` provider in ~/.dsh/profiles/desktop/cordis.patch.yml at model
   `DeepSeek-V4.1-Flash-1017` (baseURL unchanged) — after step 2 only.
7. Rollback: kit `./stop.sh`, then V4 `start-deepseek-v4-flash-dspark.sh`, re-enable
   persistence unit, run ~/bin/dspark-health.
