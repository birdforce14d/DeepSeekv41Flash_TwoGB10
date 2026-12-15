# V4.1 hand-off verification + perf/quality run — 2026-12-12 (AEDT)

Client: Mac → SSH tunnel 127.0.0.1:18890 (chat) / codex-relay 127.0.0.1:18888 (Responses). Stdlib Python, key from Keychain into process env only.
Method: streaming with `include_usage`; TTFT = send → first content/reasoning chunk; decode tok/s = (completion_tokens−1)/(last−first token chunk);
prefill tok/s = prompt_tokens/TTFT; unique random nonce per prompt (cached_tokens = 0 confirmed on every prefill run). Decode runs use `ignore_eos` so all hit 512/256 tokens.

## Performance vs reference

| Test | Measured | Reference | Δ |
|---|---|---|---|
| C1 decode, code, thinking off (3 runs) | 90.7 / 82.0 / 81.5 → **84.7** tok/s | 105.6 (code) | −20% |
| C1 decode, prose, thinking off (3 runs) | 61.0 / 62.0 / 57.2 → **60.0** tok/s | 84.2 per-stream | −29% |
| C1 decode, thinking low (code / prose) | 65.3 / 59.0 tok/s | — | |
| C1 TTFT (short prompt) | 0.19–0.22 s | 0.24 s | better |
| Prefill ~1K (1,065 tok) | 1,719 tok/s (TTFT 0.62 s) | — | |
| Prefill ~8K (8,181) | 2,380 tok/s | ~2,180 @11.6K | +9% |
| Prefill ~32K (32,667) | 2,436 tok/s | ~2,200 @46.8K | +11% |
| Prefill ~128K (131,119) | 2,311 tok/s (TTFT 56.7 s) | ~2,135 @93.3K / 2,044 @186.8K | +8–13% |
| C1 agg (256 tok) | 73.3 tok/s | 73.1 | = |
| C2 agg (sum of streams) | 94.6 (55.1 + 39.6) | 106.0 | −11% |
| C3 agg | 110.2 (39.2/31.3/39.7) | 123.7 | −11% |
| C4 agg | 125.1 (34.7/27.1/34.4/28.9) | 135.8 | −8% |
| C4 TTFT | mean 0.50 s, max 0.80 s | 0.61 s | ~ |

Wall-clock aggregate (total tokens / wall time) is lower (C2 77.2, C3 92.2, C4 104.6) because prose streams finish later; "sum of per-stream" is the comparable figure.
MemAvailable head/worker: 7.84/9.09 GiB before → 7.57/8.85 GiB after; never near the 4 GiB stop line. No 5xx, no timeouts.

## Quality gate

| Check | Result |
|---|---|
| Mini-HumanEval (10 own problems, hidden asserts, thinking low) | **10/10 pass@1** (157–955 tok, 2.5–13.8 s each) |
| Tool calls (5 requests, 2 tools) | **5/5**: finish_reason tool_calls, valid JSON args, correct tool |
| Follow-up turn with tool result | PASS — "Melbourne is currently 17°C with light rain and winds at 22 km/h." |
| Responses API via relay, streamed, function tool | PASS — run_tests {"path":"./pkg"}, status completed |

Files: bench.py, humaneval_mini.py, tools_check.py, bench_raw.jsonl, bench_summary_*.json, humaneval_mini_results.jsonl, tools_check_results.json.
