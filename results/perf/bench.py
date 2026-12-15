#!/usr/bin/env python3
"""Perf bench for DeepSeek-V4.1-Flash-1017 (TensorFold TP2) through the Mac SSH tunnel.

Stdlib only. Key is read from the macOS Keychain (item localllm-dsv41-api-key) into
this process only; never printed.

Method
- Streaming /v1/chat/completions with stream_options.include_usage.
- TTFT  = wall time from request send to first chunk carrying content or reasoning text.
- decode tok/s = (usage.completion_tokens - 1) / (t_last_token_chunk - t_first_token_chunk)
  (server-reported token count; first token excluded because it is part of TTFT).
- prefill tok/s = usage.prompt_tokens / TTFT (cached_tokens is checked and recorded).
- Every prompt starts with a unique random nonce so the prefix cache cannot hit.
- Between phases, head/worker MemAvailable are read over SSH (read-only); the run aborts
  if either is < 4 GiB, or on any HTTP 5xx / timeout.

Usage: python3 bench.py [phase ...]   phases: decode prefill concurrency (default all)
"""
import http.client, json, os, random, string, subprocess, sys, threading, time

HOST, PORT = "127.0.0.1", 18890
MODEL = "DeepSeek-V4.1-Flash-1017"
OUT = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(OUT, "bench_raw.jsonl")
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-i",
       os.path.expanduser("~/.ssh/dgx_spark_ed25519"), "owendai@192.168.1.21"]
MEM_FLOOR_GIB = 4.0


def key():
    return subprocess.run(["security", "find-generic-password", "-s", "localllm-dsv41-api-key", "-w"],
                          capture_output=True, text=True, check=True).stdout.strip()


KEY = key()


class Abort(Exception):
    pass


def mem():
    cmd = ("awk '/MemAvailable/{print $2}' /proc/meminfo; "
           "ssh -o BatchMode=yes -o ConnectTimeout=5 10.100.24.1 \"awk '/MemAvailable/{print \\$2}' /proc/meminfo\"")
    out = subprocess.run(SSH + [cmd], capture_output=True, text=True, timeout=30).stdout.split()
    h, w = (int(x) / 1048576 for x in out[:2])
    return {"head_gib": round(h, 2), "worker_gib": round(w, 2)}


def check_mem(tag):
    m = mem()
    m["tag"] = tag
    log({"kind": "mem", **m})
    print(f"  [mem {tag}] head {m['head_gib']} GiB, worker {m['worker_gib']} GiB", flush=True)
    if min(m["head_gib"], m["worker_gib"]) < MEM_FLOOR_GIB:
        raise Abort(f"MemAvailable below {MEM_FLOOR_GIB} GiB at {tag}: {m}")
    return m


_lock = threading.Lock()


def log(rec):
    rec["ts"] = time.time()
    with _lock, open(RAW, "a") as f:
        f.write(json.dumps(rec) + "\n")


def nonce():
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=24))


def stream(messages, max_tokens, effort="none", timeout=900, extra=None):
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens, "stream": True,
            "stream_options": {"include_usage": True}, "reasoning_effort": effort}
    if extra:
        body.update(extra)
    c = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    t0 = time.perf_counter()
    try:
        c.request("POST", "/v1/chat/completions", json.dumps(body),
                  {"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
        r = c.getresponse()
        if r.status != 200:
            raise Abort(f"HTTP {r.status}: {r.read()[:300]!r}")
        t_first = t_last = None
        usage, finish, text, reasoning = None, None, [], []
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            ch = json.loads(data)
            if ch.get("usage"):
                usage = ch["usage"]
            for choice in ch.get("choices", []):
                d = choice.get("delta", {})
                piece = (d.get("content") or "") + (d.get("reasoning_content") or d.get("reasoning") or "")
                if piece:
                    now = time.perf_counter()
                    t_first = t_first or now
                    t_last = now
                    (reasoning if (d.get("reasoning_content") or d.get("reasoning")) else text).append(piece)
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
    except (TimeoutError, ConnectionError, http.client.HTTPException) as e:
        raise Abort(f"request error: {type(e).__name__}: {e}")
    finally:
        c.close()
    if t_first is None or usage is None:
        raise Abort(f"no tokens/usage returned (finish={finish})")
    ttft = t_first - t0
    n = usage["completion_tokens"]
    dt = t_last - t_first
    return {"ttft_s": round(ttft, 4), "e2e_s": round(t_last - t0, 3),
            "prompt_tokens": usage["prompt_tokens"], "completion_tokens": n,
            "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
            "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            "decode_tps": round((n - 1) / dt, 2) if n > 1 and dt > 0 else None,
            "prefill_tps": round(usage["prompt_tokens"] / ttft, 1),
            "finish": finish, "text_head": "".join(text)[:120]}


CODE_PROMPT = ("Write a complete, well-commented Python module implementing an LRU cache class with "
               "get/put/delete, TTL expiry, thread safety, and a small unittest suite. Output only code.")
PROSE_PROMPT = ("Write a long, detailed essay about the history of lighthouses, their engineering, "
                "the lives of keepers, and how automation changed them. Use several paragraphs.")


def msg(prompt):
    return [{"role": "user", "content": f"[req {nonce()}] {prompt}"}]


def phase_decode(summary):
    print("== decode (single stream, max_tokens 512)", flush=True)
    rows = []
    for kind, p in (("code", CODE_PROMPT), ("prose", PROSE_PROMPT)):
        for i in range(3):
            r = stream(msg(p), 512, "none", extra={"ignore_eos": True})
            r.update(phase="decode", kind=kind, effort="none", run=i)
            log(r); rows.append(r)
            print(f"  {kind} none #{i}: ttft {r['ttft_s']}s, {r['completion_tokens']} tok, {r['decode_tps']} tok/s", flush=True)
        r = stream(msg(p), 512, "low", extra={"ignore_eos": True})
        r.update(phase="decode", kind=kind, effort="low", run=0)
        log(r); rows.append(r)
        print(f"  {kind} low: ttft {r['ttft_s']}s, {r['completion_tokens']} tok (reasoning {r['reasoning_tokens']}), {r['decode_tps']} tok/s", flush=True)
    summary["decode"] = rows


WORDS = ("alpha river stone quiet market lantern copper garden signal winter harbor velvet orbit "
         "meadow cipher anchor timber falcon ember prism canyon violet thunder marble saddle beacon "
         "willow summit fabric glacier mosaic pepper ribbon tundra walnut").split()


def filler(n_words, rng):
    return " ".join(rng.choice(WORDS) for _ in range(n_words))


def phase_prefill(summary):
    print("== prefill (max_tokens 16, thinking off)", flush=True)
    rng = random.Random()
    # calibrate tokens/word with a small request
    cal = stream(msg("Reply OK.\n" + filler(2000, rng)), 4, "none")
    tpw = (cal["prompt_tokens"] - 15) / 2000
    print(f"  calibration: {tpw:.3f} tok/word", flush=True)
    rows = []
    for target in (1024, 8192, 32768, 131072):
        words = int(target / tpw)
        p = "Read the following text, then reply with just the word OK.\n" + filler(words, rng)
        r = stream(msg(p), 16, "none", timeout=1200)
        r.update(phase="prefill", target=target)
        log(r); rows.append(r)
        print(f"  ~{target}: prompt {r['prompt_tokens']} tok (cached {r['cached_tokens']}), ttft {r['ttft_s']}s, "
              f"prefill {r['prefill_tps']} tok/s", flush=True)
        check_mem(f"after prefill {target}")
    summary["prefill"] = rows


def phase_concurrency(summary):
    print("== concurrency (max_tokens 256, thinking off)", flush=True)
    out = {}
    for n in (1, 2, 3, 4):
        res, errs = [None] * n, []

        def run(i):
            try:
                res[i] = stream(msg(PROSE_PROMPT if i % 2 else CODE_PROMPT), 256, "none",
                                extra={"ignore_eos": True})
            except Abort as e:
                errs.append(str(e))

        t0 = time.perf_counter()
        th = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        [t.start() for t in th]
        [t.join() for t in th]
        wall = time.perf_counter() - t0
        if errs:
            raise Abort(f"C{n}: {errs}")
        tot = sum(r["completion_tokens"] for r in res)
        # aggregate = total tokens / span from first-token to last-token across streams
        agg = tot / wall
        per = [r["decode_tps"] for r in res]
        rec = {"phase": "concurrency", "n": n, "per_stream_tps": per,
               "mean_per_stream_tps": round(sum(per) / n, 2),
               "sum_per_stream_tps": round(sum(per), 2),
               "agg_wall_tps": round(agg, 2), "wall_s": round(wall, 3),
               "ttft_s": [r["ttft_s"] for r in res], "mean_ttft_s": round(sum(r["ttft_s"] for r in res) / n, 3),
               "tokens": [r["completion_tokens"] for r in res]}
        log(rec)
        out[n] = rec
        print(f"  C{n}: per-stream {per}, sum {rec['sum_per_stream_tps']}, agg(wall) {rec['agg_wall_tps']} tok/s, "
              f"ttft {rec['ttft_s']}", flush=True)
    summary["concurrency"] = out
    check_mem("after concurrency")


def main():
    phases = sys.argv[1:] or ["decode", "prefill", "concurrency"]
    summary = {"started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "phases": phases}
    summary["mem_before"] = check_mem("before")
    try:
        for p in phases:
            globals()["phase_" + p](summary)
    except Abort as e:
        summary["aborted"] = str(e)
        print("ABORT:", e, flush=True)
    summary["mem_after"] = check_mem("after")
    name = os.path.join(OUT, f"bench_summary_{'_'.join(phases)}.json")
    with open(name, "w") as f:
        json.dump(summary, f, indent=2)
    print("summary ->", name)


if __name__ == "__main__":
    main()
