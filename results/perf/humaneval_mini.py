#!/usr/bin/env python3
"""Mini HumanEval-style gate (10 hand-written problems, hidden asserts) for DeepSeek-V4.1-Flash-1017.

Asks the model for the function only (reasoning_effort=low, served default temperature),
extracts the code, runs it with the hidden asserts in a fresh subprocess (python -I, 10 s
timeout, temp dir). Reports pass@1 per problem. Results -> humaneval_mini_results.jsonl.
"""
import http.client, json, os, re, subprocess, sys, tempfile, time

HOST, PORT, MODEL = "127.0.0.1", 18890, "DeepSeek-V4.1-Flash-1017"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "humaneval_mini_results.jsonl")
KEY = subprocess.run(["security", "find-generic-password", "-s", "localllm-dsv41-api-key", "-w"],
                     capture_output=True, text=True, check=True).stdout.strip()

PROBLEMS = [
    ("rle_encode", '''def rle_encode(s: str) -> str:
    """Run-length encode s: consecutive runs become <count><char>, e.g. "aaabcc" -> "3a1b2c".
    Empty string -> "". Case-sensitive."""''',
     ['assert rle_encode("aaabcc") == "3a1b2c"', 'assert rle_encode("") == ""',
      'assert rle_encode("a") == "1a"', 'assert rle_encode("aA") == "1a1A"',
      'assert rle_encode("zzzzzzzzzzzz") == "12z"', 'assert rle_encode("abab") == "1a1b1a1b"']),
    ("flatten", '''def flatten(xs: list) -> list:
    """Flatten arbitrarily nested lists (and tuples) into a flat list, preserving order.
    Strings are atoms and must not be split."""''',
     ['assert flatten([1,[2,[3,[4]],5]]) == [1,2,3,4,5]', 'assert flatten([]) == []',
      'assert flatten([[],[[]]]) == []', 'assert flatten(["ab",("c",["d"])]) == ["ab","c","d"]',
      'assert flatten([0,[None,[False]]]) == [0,None,False]']),
    ("invert_dict", '''def invert_dict(d: dict) -> dict:
    """Invert a dict mapping key->value into value->sorted list of keys that had that value.
    Keys are mutually comparable."""''',
     ['assert invert_dict({"a":1,"b":2,"c":1}) == {1:["a","c"],2:["b"]}', 'assert invert_dict({}) == {}',
      'assert invert_dict({3:"x",1:"x",2:"y"}) == {"x":[1,3],"y":[2]}']),
    ("balanced", '''def balanced(s: str) -> bool:
    """Return True if all brackets ()[]{} in s are balanced and properly nested.
    Other characters are ignored."""''',
     ['assert balanced("") is True', 'assert balanced("a(b[c]{d}e)f") is True', 'assert balanced("(]") is False',
      'assert balanced("((") is False', 'assert balanced("())(") is False', 'assert balanced("{[()()]}") is True',
      'assert balanced("}") is False']),
    ("partitions", '''def partitions(n: int) -> int:
    """Number of integer partitions of n (order does not matter). partitions(0) == 1,
    negative n -> 0. Must handle n up to 200 quickly."""''',
     ['assert partitions(0) == 1', 'assert partitions(-3) == 0', 'assert partitions(5) == 7',
      'assert partitions(10) == 42', 'assert partitions(100) == 190569292',
      'assert partitions(200) == 3972999029388']),
    ("merge_intervals", '''def merge_intervals(iv: list) -> list:
    """Merge overlapping or touching closed intervals [a,b] (a<=b). Input may be unsorted.
    Return sorted list of [a,b] lists. [1,2] and [2,3] merge to [1,3]."""''',
     ['assert merge_intervals([]) == []', 'assert merge_intervals([[1,3],[2,6],[8,10],[15,18]]) == [[1,6],[8,10],[15,18]]',
      'assert merge_intervals([[5,6],[1,2],[2,3]]) == [[1,3],[5,6]]', 'assert merge_intervals([[1,10],[2,3]]) == [[1,10]]',
      'assert merge_intervals([[0,0]]) == [[0,0]]']),
    ("word_freq", '''def word_freq(text: str, k: int) -> list:
    """Return the k most frequent words as (word, count) tuples. Words are maximal runs of
    ASCII letters, compared case-insensitively and returned lowercase. Ties broken alphabetically.
    If fewer than k distinct words, return all."""''',
     ['assert word_freq("The the THE cat, cat; dog!", 2) == [("the",3),("cat",2)]',
      'assert word_freq("", 3) == []', 'assert word_freq("b a c a b", 5) == [("a",2),("b",2),("c",1)]',
      'assert word_freq("it\'s x2 x", 2) == [("x",2),("it",1)]']),
    ("roman", '''def to_roman(n: int) -> str:
    """Convert 1 <= n <= 3999 to an uppercase Roman numeral. Raise ValueError otherwise."""''',
     ['assert to_roman(1) == "I"', 'assert to_roman(4) == "IV"', 'assert to_roman(1994) == "MCMXCIV"',
      'assert to_roman(3999) == "MMMCMXCIX"',
      'import contextlib\ntry:\n    to_roman(0)\n    raise SystemExit(1)\nexcept ValueError:\n    pass',
      'try:\n    to_roman(4000)\n    raise SystemExit(1)\nexcept ValueError:\n    pass']),
    ("deep_get", '''def deep_get(obj, path: str, default=None):
    """Get a value from nested dicts/lists by dotted path, e.g. "a.b.0.c". Numeric segments
    index lists (negative allowed). Return default if any step is missing or invalid.
    Empty path returns obj."""''',
     ['assert deep_get({"a":{"b":[{"c":5}]}}, "a.b.0.c") == 5', 'assert deep_get({"a":1}, "a.x", 7) == 7',
      'assert deep_get([1,[2,3]], "1.-1") == 3', 'assert deep_get({"a":[1]}, "a.5") is None',
      'assert deep_get({"x":1}, "") == {"x":1}', 'assert deep_get({"0":"s"}, "0") == "s"',
      'assert deep_get({"a":None}, "a.b", "d") == "d"']),
    ("permutations_unique", '''def unique_perms(s: str) -> list:
    """Return all distinct permutations of s as a sorted list of strings. "" -> [""]."""''',
     ['assert unique_perms("") == [""]', 'assert unique_perms("aab") == ["aab","aba","baa"]',
      'assert unique_perms("abc") == ["abc","acb","bac","bca","cab","cba"]',
      'assert len(unique_perms("aabbcc")) == 90', 'assert unique_perms("aaaa") == ["aaaa"]']),
]


def ask(sig):
    prompt = ("Implement the following Python function. Return ONLY the complete function "
              "definition (plus any imports it needs) in one ```python code block, no tests, no prose.\n\n" + sig)
    body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 8192, "reasoning_effort": "low"}
    c = http.client.HTTPConnection(HOST, PORT, timeout=600)
    t = time.perf_counter()
    c.request("POST", "/v1/chat/completions", json.dumps(body),
              {"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    r = c.getresponse()
    data = json.loads(r.read())
    if r.status != 200:
        raise RuntimeError(f"HTTP {r.status}: {data}")
    m = data["choices"][0]["message"]
    return m.get("content") or "", data.get("usage", {}), round(time.perf_counter() - t, 2), data["choices"][0].get("finish_reason")


def extract(text):
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
    return max(blocks, key=len) if blocks else text


def run(code, tests):
    src = code + "\n\n" + "\n".join(tests) + "\nprint('ALL_PASS')\n"
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "cand.py")
        open(p, "w").write(src)
        try:
            r = subprocess.run([sys.executable, "-I", p], cwd=d, capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            return False, "timeout"
    ok = r.returncode == 0 and "ALL_PASS" in r.stdout
    return ok, (r.stderr.strip().splitlines() or [""])[-1][:200]


def main():
    passed = 0
    open(OUT, "w").close()
    for name, sig, tests in PROBLEMS:
        try:
            text, usage, secs, fin = ask(sig)
            ok, err = run(extract(text), tests)
        except Exception as e:
            text, usage, secs, fin, ok, err = "", {}, None, None, False, f"request: {e}"
        passed += ok
        rec = {"problem": name, "pass": ok, "error": None if ok else err, "secs": secs, "finish": fin,
               "completion_tokens": usage.get("completion_tokens"), "answer": text}
        open(OUT, "a").write(json.dumps(rec) + "\n")
        print(f"{name:20s} {'PASS' if ok else 'FAIL'}  {secs}s  {usage.get('completion_tokens')} tok  {'' if ok else err}", flush=True)
    print(f"pass@1 = {passed}/{len(PROBLEMS)}")


if __name__ == "__main__":
    main()
