"""Warm KEV after it starts: a few representative prefills so the CUDA graphs
for the shapes Guardian actually asks in are captured before the first real
adjudication, not during it."""
import json
import os
import sys
import time
import urllib.error
import urllib.request

URL = os.environ.get("KEV_URL", "http://172.17.0.1:8009") + "/v1/systemone"
SHORT = "Customer Ravi Menon, PAN ABCDE1234F, rang about invoice 2291."
LONG = SHORT + (" He lives at 12 MG Road, Bengaluru 560001, holds card "
                "4111 1111 1111 1111 and account HDFC0001234. ") * 12

def ask(state, n_q):
    qs = {f"q{i}": {"type": "choice",
                    "instructions": f"Is token {i} a real identifier in this text?",
                    "criteria": {"yes": "it is", "no": "it is not"}}
          for i in range(n_q)}
    body = json.dumps({"state": state, "model": "kev-latest", "questions": qs}).encode()
    r = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(r, timeout=300) as resp:
        resp.read()
    return (time.time() - t) * 1000

# Wait for the server to answer at all, then warm the shapes.
for _ in range(90):
    try:
        urllib.request.urlopen(URL.rsplit("/", 1)[0] + "/models", timeout=5).read()
        break
    except Exception:
        time.sleep(5)
else:
    print("kev did not come up in 450s", file=sys.stderr)
    sys.exit(1)

for state, n in ((SHORT, 1), (SHORT, 4), (LONG, 1), (LONG, 4), (LONG, 8)):
    try:
        ms = ask(state, n)
        print(f"warmed kev: {len(state):5d} chars, {n} question(s) -> {ms:7.1f} ms", flush=True)
    except Exception as exc:
        print(f"kev warmup shape ({len(state)}, {n}) failed: {exc}", file=sys.stderr)
