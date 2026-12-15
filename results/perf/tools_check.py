#!/usr/bin/env python3
"""Tool-call + Responses-API checks for DeepSeek-V4.1-Flash-1017.

1) 5 chat requests (tunnel :18890) with tools get_weather(city) and run_tests(path):
   finish_reason == tool_calls, args are valid JSON with the required key, right tool chosen.
2) One follow-up turn feeding a tool result back -> final text answer.
3) One streamed /v1/responses request through codex-relay (:18888) with a function tool.
Results -> tools_check_results.json
"""
import http.client, json, os, subprocess, time

MODEL = "DeepSeek-V4.1-Flash-1017"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools_check_results.json")
KEY = subprocess.run(["security", "find-generic-password", "-s", "localllm-dsv41-api-key", "-w"],
                     capture_output=True, text=True, check=True).stdout.strip()

TOOLS = [
    {"type": "function", "function": {"name": "get_weather", "description": "Get current weather for a city.",
     "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}},
    {"type": "function", "function": {"name": "run_tests", "description": "Run the test suite at a path and return results.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
]
CASES = [
    ("What's the weather like in Sydney right now?", "get_weather", "city"),
    ("Please run the tests in ./tests/unit and tell me if they pass.", "run_tests", "path"),
    ("Is it raining in Tokyo?", "get_weather", "city"),
    ("Execute the test suite located at src/app/tests.", "run_tests", "path"),
    ("I'm flying to Paris tomorrow; check the current weather there.", "get_weather", "city"),
]


def post(port, path, body, stream=False):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=300)
    c.request("POST", path, json.dumps(body), {"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    r = c.getresponse()
    if stream:
        return r.status, r
    return r.status, json.loads(r.read())


def chat(messages):
    st, d = post(18890, "/v1/chat/completions",
                 {"model": MODEL, "messages": messages, "tools": TOOLS, "max_tokens": 2048, "reasoning_effort": "low"})
    assert st == 200, (st, d)
    return d["choices"][0]


def main():
    res = {"tool_calls": [], "followup": None, "responses_api": None}
    for prompt, want, arg in CASES:
        t = time.perf_counter()
        ch = chat([{"role": "user", "content": prompt}])
        calls = ch["message"].get("tool_calls") or []
        rec = {"prompt": prompt, "finish": ch.get("finish_reason"), "n_calls": len(calls),
               "secs": round(time.perf_counter() - t, 2)}
        if calls:
            fn = calls[0]["function"]
            rec["tool"] = fn["name"]
            try:
                a = json.loads(fn["arguments"]); rec["args"] = a; rec["json_ok"] = arg in a and isinstance(a[arg], str)
            except Exception:
                rec["json_ok"] = False; rec["args_raw"] = fn["arguments"]
        rec["pass"] = rec["finish"] == "tool_calls" and rec.get("tool") == want and rec.get("json_ok", False)
        res["tool_calls"].append(rec)
        print(f"{'PASS' if rec['pass'] else 'FAIL'} {rec['finish']} {rec.get('tool')} {rec.get('args')} ({rec['secs']}s)", flush=True)

    # follow-up turn with a tool result
    msgs = [{"role": "user", "content": "What's the weather in Melbourne? Answer in one sentence."}]
    ch = chat(msgs)
    call = ch["message"]["tool_calls"][0]
    msgs.append({"role": "assistant", "content": ch["message"].get("content") or "", "tool_calls": [call]})
    msgs.append({"role": "tool", "tool_call_id": call["id"],
                 "content": json.dumps({"city": "Melbourne", "temp_c": 17, "condition": "light rain", "wind_kmh": 22})})
    fin = chat(msgs)
    text = fin["message"].get("content") or ""
    ok = fin.get("finish_reason") == "stop" and "17" in text and "rain" in text.lower()
    res["followup"] = {"pass": ok, "finish": fin.get("finish_reason"), "answer": text}
    print(f"{'PASS' if ok else 'FAIL'} follow-up: {text!r}", flush=True)

    # Responses API through codex-relay, streamed, with a function tool
    body = {"model": MODEL, "stream": True, "reasoning": {"effort": "low"},
            "input": [{"role": "user", "content": [{"type": "input_text", "text": "Run the tests in ./pkg and report."}]}],
            "tools": [{"type": "function", "name": "run_tests", "description": "Run tests at path.",
                       "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}]}
    t = time.perf_counter()
    st, r = post(18888, "/v1/responses", body, stream=True)
    events, fcall, completed, ttfe = {}, None, None, None
    for raw in r:
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        ttfe = ttfe or round(time.perf_counter() - t, 3)
        try:
            ev = json.loads(line[5:])
        except Exception:
            continue
        et = ev.get("type", "?")
        events[et] = events.get(et, 0) + 1
        if et == "response.output_item.done" and ev.get("item", {}).get("type") == "function_call":
            fcall = ev["item"]
        if et == "response.completed":
            completed = ev.get("response", {}).get("status")
    args_ok = False
    if fcall:
        try:
            args_ok = "path" in json.loads(fcall.get("arguments", "{}"))
        except Exception:
            pass
    ok = st == 200 and fcall is not None and fcall.get("name") == "run_tests" and args_ok and completed == "completed"
    res["responses_api"] = {"pass": ok, "http": st, "first_event_s": ttfe, "secs": round(time.perf_counter() - t, 2),
                            "function_call": {k: fcall.get(k) for k in ("name", "arguments")} if fcall else None,
                            "status": completed, "event_counts": events}
    print(f"{'PASS' if ok else 'FAIL'} responses: http {st}, call {res['responses_api']['function_call']}, status {completed}", flush=True)
    json.dump(res, open(OUT, "w"), indent=2)


if __name__ == "__main__":
    main()
