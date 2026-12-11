# Deployment guide — reproduce the V4.1 Flash TP2 setup from scratch

For another engineer or AI agent to deploy the same setup accurately. All pins are
frozen; do not bump them without re-running preflight and the dry run.

**Evidence base:** reference run
`tonyd2wild/DeepSeek-V4.1-Flash-TP2-and-TP4-DGX-Sparks` `runs/2026-10-18-1017-tensorfold-tp2`
(TP2: 73.1 tok/s C1, 106/135.8 C2/C4, 27.1 s load, 1M needle, eval69 97.1).

## Fixed pins

| Item | Pin |
|---|---|
| Weights | `Mia-AiLab/DeepSeek-V4.1-Flash-1017-EXL3-EAQ-v1-2.9-bpw` @ `45ee5d0fd106c94a3d77f721e09cbb2f50e5a16b` |
| Engram tables | `deepseek-ai/DeepSeek-V4.1-Flash-1017` @ `1bae0e1088993b9b82de08f59de5be5a34e42170`, shards 47/48 only |
| Kit | `MiaAI-Lab/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks` @ `c7f2b85100f0a7b099c92a4e21825e30d93c9c51` |
| Container base | `nvcr.io/nvidia/pytorch:26.07-py3` (image built locally, no published one at these pins) |
| Serve name | `DeepSeek-V4.1-Flash-1017` |
| Context / streams | 1048576 / 4, max-tokens 32768 |

## Topology

| Role | Host | LAN | Fabric |
|---|---|---|---|
| Rank 0 (head) | `spark-de8b` 192.168.1.21 | 192.168.1.21 | 10.100.24.2, RoCE `rocep1s0f1`+`roceP2p1s0f1`, GID 3 |
| Rank 1 (worker) | `spark-9964` 192.168.1.22 | 192.168.1.22 | 10.100.24.1 |

Engine binds head loopback `127.0.0.1:8888`, API key in
`~/.local/state/dsv41-tensorfold/api-key` (mode 600, never printed).

Mac path: Codex/DSH → codex-relay `127.0.0.1:18888` (Responses→Chat) → SSH tunnel
`127.0.0.1:18890` → head `127.0.0.1:8888`.

## Steps

### 0. Prerequisites (head, one-time)
```bash
# hf CLI in ~/.local/bin (not on default PATH)
python3 -m pip install -U huggingface_hub          # provides hf; hf_xet already present
mkdir -p ~/.cache/hf-dsv41                          # user-owned cache (hub dir is root-owned from V4)
```

### 1. Preflight (Mac, read-only)
```bash
./scripts/preflight.sh | tee results/preflight-$(date -u +%Y%m%dT%H%M%SZ).log
```
Pass criteria: both nodes reachable, driver match (580.173.02 today), ≥560 GB head /
≥360 GB worker free, docker + nvidia container runtime, both RoCE rails ACTIVE 200G,
hf CLI present. Note head MemAvailable — V4 serving leaves only ~7–9 GiB.

### 2. Clone the kit and write local config (head)
```bash
git clone https://github.com/MiaAI-Lab/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks \
  ~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks
cd ~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks
git checkout c7f2b85100f0a7b099c92a4e21825e30d93c9c51
```
Copy this folder's `config/local.sh` to the kit as `scripts/local.sh`
(mode 600). Key fields: WORKER/FABRIC_PEER `10.100.24.1`, HOST `127.0.0.1`, PORT 8888,
API_KEY 1, SERVED_NAME `DeepSeek-V4.1-Flash-1017`, MODEL_ID + MODEL_REVISION per pins
above, `HF_CACHE=/home/owendai/.cache/hf-dsv41`, CONTEXT 1048576, PARALLEL 4,
MAX_TOKENS 32768.

### 3. Download weights (head, resumable, low-memory)
```bash
bash ~/dsv41-download.sh          # checkpoint step: no xet, 1.5 GB cgroup, MemAvailable guard
```
Checkpoint (196 GiB): 64 files, no xet needed. **Engram step (shards 47/48, ~101.5 GB
each) needs xet** — re-run just that step with xet enabled (hf_xet 1.8.2 is installed).
**Use `$HF_CACHE/hub` as `--cache-dir`** (the kit verifies both shards by sha256 there;
a bare `$HF_CACHE` writes a stray layout and drops shard 47 — see ENGINEERING-NOTE
Finding 2):
```bash
export PATH=$HOME/.local/bin:$PATH HF_HOME=/home/owendai/.cache/hf-dsv41
systemd-run --user --scope --quiet -p MemoryMax=1536M -p MemorySwapMax=0 \
  hf download deepseek-ai/DeepSeek-V4.1-Flash-1017 \
  --revision 1bae0e1088993b9b82de08f59de5be5a34e42170 \
  model-00047-of-00048.safetensors model-00048-of-00048.safetensors \
  model.safetensors.index.json config.json \
  --cache-dir /home/owendai/.cache/hf-dsv41/hub --max-workers 2
```
(If the memory guard trips while V4 serves, do this step after V4 stops instead.)
Log: `~/dsv41-download.log`, ends with `DONE` or `GUARD`.
Verify after: `ls ~/.cache/hf-dsv41/hub/models--deepseek-ai--DeepSeek-V4.1-Flash-1017/snapshots/1bae0e10*/`
must show **both** `model-00047-*` and `model-00048-*` as non-dangling symlinks.

### 4. NFS export to the worker (head, sudo, before cutover)
```bash
sudo apt install -y nfs-kernel-server
echo "/home/owendai/.cache/hf-dsv41 10.100.24.1(ro,no_subtree_check,all_squash,anonuid=1000,anongid=1000)" | sudo tee -a /etc/exports
sudo exportfs -ra && sudo exportfs -v
```
`all_squash,anonuid=1000,anongid=1000` is required: head `~` is `drwxr-x---` and
`~/.cache` is `drwx------`, so the worker cannot traverse them without it.

### 5. Dry run (head)
```bash
cd ~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks && DRY_RUN=1 ./start.sh
```
Must show: both rails ACTIVE, GID 3, rendezvous `10.100.24.2:29620`, 0 warnings.

### 6. Cutover (HUMAN go-ahead; V4 goes down)
```bash
sudo systemctl stop localllm-deepseek-pair.service
sudo systemctl disable localllm-deepseek-pair.service
```
Confirm container absent on both ranks and :8888 clear. Then start the engine
**with the key off first** — `validate.py` sends no API key and would 401 against a
keyed server. In the kit's `scripts/local.sh` set `API_KEY=0`, then:
```bash
cd ~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks
export PATH=$HOME/.local/bin:$PATH
./start.sh            # prepare.sh builds the image (needs the memory), then rank 1, then rank 0
```
Require `is now LIVE! on port 8888`. Check both containers `dsv41-1017-exl3-tf` and
the memguard log.

### 7. Validate (head)
```bash
cd ~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks
python3 tools/validate.py http://127.0.0.1:8888 --model DeepSeek-V4.1-Flash-1017
API_URL=http://127.0.0.1:8888 python3 tools/toolcheck.py
```
Then turn the key on: set `API_KEY=1` in `scripts/local.sh` and `./stop.sh && ./start.sh`
again. The key file `~/.local/state/dsv41-tensorfold/api-key` (mode 600) is generated
by the first start; `toolcheck.py`/`client.py` read it automatically, `validate.py` does
not send keys (hence the API_KEY=0 first pass). Never print the key.

### 8. Mac side (Codex + DSH) — after the server is up
```bash
# free port 18888: the V4 tunnel is a launchd agent that respawns on kill —
launchctl bootout gui/$(id -u)/com.qingdai.spark-tunnel
launchctl disable  gui/$(id -u)/com.qingdai.spark-tunnel   # re-enable for rollback
brew install pipx && pipx install codex-relay   # plain pip install hits PEP 668
# store the key (pipe from the head; verify length — a truncated paste gives a 401):
ssh owendai@192.168.1.21 'cat ~/.local/state/dsv41-tensorfold/api-key' | pbcopy
security add-generic-password -U -a "$USER" -s localllm-dsv41-api-key -w "$(pbpaste)"
security find-generic-password -a "$USER" -s localllm-dsv41-api-key -w | wc -c   # expect 50
./scripts/codex-v41.sh                       # tunnel :18890 + relay :18888, leave attached
cp config/codex-dsv41.config.toml.example ~/.codex/dsv41.config.toml   # from this folder
codex --profile dsv41                        # smoke-test in a scratch repo
```
Smoke test must confirm: tool calls work, reasoning/thinking passes through the relay,
streaming works.

### 9. DSH wiring (test first)
DSH's `spark` provider in `~/.dsh/profiles/desktop/cordis.patch.yml` keeps
`baseURL http://127.0.0.1:18888/v1` (codex-relay). **Test before changing anything**:
the relay holds the TensorFold key, so DSH's `DSPARK_API_KEY` may not matter at all.
If the model entry must change:
- model id **`DeepSeek-V4.1-Flash-1017`**, `contextWindow 1048576`, input `[text, image]`
- while V4 serves, keep the old `deepseek-v4-flash-vision-exp` entry.

### 10. Rollback drill
```bash
cd ~/DeepSeek-v4.1-Flash-1017-2x-DGX-Sparks && ./stop.sh
sudo systemctl enable --now localllm-deepseek-pair.service   # V4 back up
# Mac: close the V4.1 tunnel/relay, reopen the V4 tunnel on 18888
~/bin/dspark-health          # must return VERDICT=HEALTHY
```