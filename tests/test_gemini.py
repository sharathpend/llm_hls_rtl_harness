#!/usr/bin/env python3
"""Test of the gemini provider with the real google-genai package and a fake server on localhost. No key, no cost."""

import contextlib
import glob
import http.server
import io
import json
import os
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import run_harness  # noqa: E402
from test_harness import GOOD, answer  # noqa: E402

try:
    from google import genai  # noqa: F401
except ImportError:
    print("google-genai is not installed: skipped")
    sys.exit(0)

seen, tier = [], ["flex"]


class Fake(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        text = answer(GOOD["rtl"])
        usage = dict(promptTokenCount=100000, cachedContentTokenCount=60000, candidatesTokenCount=10000)
        usage.update(thoughtsTokenCount=30000, serviceTier=tier[0])
        part = [{"text": text}]
        body = dict(candidates=[dict(content=dict(role="model", parts=part), finishReason="STOP")], usageMetadata=usage)
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["GOOGLE_GEMINI_BASE_URL"] = "http://127.0.0.1:%d" % srv.server_port
    os.environ["FAKE_KEY"] = "test"
    args = "--flow rtl --target SamplerZ --no-ip-doc --sim quick --provider gemini --model gemini-test --key-env FAKE_KEY "
    args += "--effort high --service-tier flex --price-in 1 --price-cached 0.2 --price-out 6 --budget-usd 5"
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        for t, want in (("flex", None), ("standard", "service_tier")):
            tier[0], out = t, io.StringIO()
            with contextlib.redirect_stdout(out):
                run_harness.main(args.split() + ["--out", os.path.join(tmp, t)])
            top = glob.glob(os.path.join(tmp, t, "2*"))[0]
            with open(os.path.join(tmp, t, "ledger.jsonl")) as f:
                usd = json.loads(f.readline())["usd"]
            with open(os.path.join(top, "summary.json")) as f:
                s = json.load(f)
            body = json.dumps(seen[-1][1])
            for name, ok in (
                ("request uses v1beta", seen[-1][0].startswith("/v1beta/models/gemini-test:generateContent")),
                ("request has the tier", '"serviceTier": "flex"' in body or '"service_tier": "flex"' in body),
                ("request has the thinking level", '"thinkinglevel": "high"' in body.lower().replace("_", "")),
                ("cost with cached and thinking tokens", abs(usd - 0.292) < 1e-9),
                ("billed at %s: stop is %s" % (t, want), s["stopped"] == want and s["runs"][0]["passed"]),
            ):
                bad += not ok
                print("%-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else "  %s %s %s" % (usd, s, body[-400:])))
    print("test_gemini -> %s" % ("FAIL" if bad else "PASS"))
    return bad


if __name__ == "__main__":
    sys.exit(main())
