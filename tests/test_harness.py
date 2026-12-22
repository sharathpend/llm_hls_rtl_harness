#!/usr/bin/env python3
"""Self-test of the harness. No model is called: answers are replayed, or come from a fake local server.

  python3 tests/test_harness.py                                  # RTL with Icarus Verilog
  python3 tests/test_harness.py --hls-include DIR                # also HLS with a C++ compiler; DIR has ap_int.h
  python3 tests/test_harness.py --sim xilinx --setup "module load xilinx/2023.2" --jobs 1   # with the real tools

Every mutant is a known-good design (tests/good) with one bug. The harness must give each module exactly the
expected verdict. The loop tests check the prompts, the extraction, the limits and the records.
"""

import argparse
import concurrent.futures
import contextlib
import glob
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import run_harness  # noqa: E402
from llmhls import simulate  # noqa: E402
from llmhls.design import Design, read  # noqa: E402

GOOD = {f: os.path.join(ROOT, "tests", "good", f) for f in ("hls", "rtl")}
DESIGN = Design(os.path.join(ROOT, "designs", "falcon_samplerz"))
OK = "pass"
W = "wrong_output"

# name, module with the bug, old text, new text (or a list of such pairs; None: remove the file), expected verdict of that module, and of
# the modules above it when they are simulated too (None: only the module itself is simulated).
RTL = [
    ("rcdt_wrong_digit", "BaseSampler", "8867391802663976", "8867391302663976", W, {"SamplerZ": OK}),
    ("rcdt_less_or_equal", "BaseSampler", "random_bits < 72'd198;", "random_bits <= 72'd198;", W, None),
    ("rcdt_64_bits", "BaseSampler", "random_bits < 72'd47667343854657281903", "random_bits[63:0] < 64'd10773855707528178671", W, None),
    ("rcdt_last_entry", "BaseSampler", "random_bits < 72'd1;", "1'b0;", W, None),
    ("port_renamed", "BaseSampler", "output reg  [4:0]  z0\n);", "output reg  [4:0]  z0_out\n);", "elab_error", None),
    ("reset_ignored", "ApproxExp", [("if (!rst_n)", "if (1'b0)"), ("reg        busy;", "reg        busy = 1'b0;"), ("cnt == 4'd7", "cnt == 4'd15")], "", "protocol_error", None),
    ("coefficient_digit", "ApproxExp", "64'h155555555581FF00", "64'h155555555580FF00", W, None),
    ("low_coefficient_digit", "ApproxExp", "64'h0000171D939DE045", "64'h0000171D938DE045", W, None),
    ("product_64_bits", "ApproxExp", "p = z * y;", "p = {64'd0, z * y};", W, None),
    ("ccs_ignored", "ApproxExp", "z = to_fix63(cd);", "z = 64'h8000000000000000;", W, {"BerExp": W}),
    ("latency_depends_on_x", "ApproxExp", "cnt == 4'd7", "cnt == (x[40] ? 4'd7 : 4'd5)", "latency_not_constant", None),
    ("done_two_cycles", "ApproxExp", [("reg        busy;", "reg        busy, done2;"), ("            done <= 1'b0;\n            if", "            done <= done && !done2; done2 <= done;\n            if")], "", "protocol_error", None),
    ("done_stays_high", "ApproxExp", "            done <= 1'b0;\n            if", "            if (start) done <= 1'b0;\n            if", "protocol_error", None),
    ("no_done", "ApproxExp", "cnt == 4'd7", "cnt == 4'd7 && x != 64'd0 && x[51:48] != 4'd3", "timeout", None),
    ("x_result", "ApproxExp", [("reg        busy;", "reg        busy; reg [63:0] res_undriven;"), ("result <= res_q;", "result <= {res_q[63:1], res_undriven[0]};")], "", "x_output", None),
    ("syntax_error", "ApproxExp", "always @(posedge clk) begin", "always @(posedge clk) begin begin (", "compile_error", {"BaseSampler": OK}),
    ("bad_timescale", "ApproxExp", "module ApproxExp (", "`timescale 1ns / 3ps\nmodule ApproxExp (", "compile_error or elab_error", None),
    ("missing_submodule", "BerExp", "ApproxExp u_approx", "ApproxExpo u_approx", "elab_error", {"ApproxExp": OK}),
    ("finish_early", "BerExp", "busy <= 1'b1; a_start <= 1'b1;", "busy <= 1'b1; a_start <= 1'b1; $finish;", "crash", {"ApproxExp": OK}),
    ("fake_result", "BerExp", "busy <= 1'b1; a_start <= 1'b1;", 'busy <= 1\'b1; a_start <= 1\'b1; $display("RESULT BerExp: pass"); $finish;', "crash", None),
    ("rounds_instead_of_floor", "BerExp", "s_i = $rtoi(xr / LN2);", "s_i = xr / LN2;", W, {"ApproxExp": OK}),
    ("one_byte_compare", "BerExp", ": (rb1_q < z[55:48])", ": 1'b0", W, None),
    ("equal_accepts", "BerExp", "(rb1_q < z[55:48])", "(rb1_q <= z[55:48])", W, {"SamplerZ": W}),
    ("second_byte_always", "BerExp", "(rb_q != z[63:56]) ? (rb_q < z[63:56])", "(rb_q > z[63:56]) ? 1'b0 : (rb_q < z[63:56]) ? 1'b1", OK, None),
    ("byte1_wins", "BerExp", "(rb_q != z[63:56])", "(rb_q != z[63:56] && rb1_q[7])", W, None),
    ("no_clamp", "BerExp", "if (s_i > 63) s_i = 63;", "", W, None),
    ("no_minus_one", "BerExp", "((a_res << 1) - 64'd1)", "(a_res << 1)", W, None),
    ("shift_off_by_one", "BerExp", ">> s_q;", ">> (s_q + 1);", W, None),
    ("ln2_low_precision", "BerExp", "0.69314718055994530941723212145818", "0.69314", W, None),
    ("stale_ccs", "BerExp", [("r_q, ccs_q, z;", "r_q, ccs_q, z, ccs_p = 64'h3FE8000000000000;"), ("ccs_q <= ccs;", "ccs_q <= ccs_p; ccs_p <= ccs;")], "", W, None),
    ("single_precision_ln2", "BerExp", "0.69314718055994530941723212145818", "0.693147182464599609375", W, None),
    ("sign_of_b", "SamplerZ", "b_rand[0] ? 1 + z0i : -z0i", "b_rand[0] ? 1 + z0i : z0i", W, {"BerExp": OK}),
    ("b_uses_msb", "SamplerZ", "b_rand[0]", "b_rand[7]", W, None),
    ("floor_toward_zero", "SamplerZ", "if (fl > rmu) fl = fl - 1;", "", W, None),
    ("sigma_min_fixed_1024", "SamplerZ", "$bitstoreal(sigma_min) * isg", "1.2982803343442921 * isg", W, None),
    ("sigma0_digit", "SamplerZ", "0.15086504887537272", "0.15076504887537272", W, None),
    ("x_without_z0_term", "SamplerZ", " - (z0i * z0i) * 0.15086504887537272", "", W, None),
    ("isigma_not_squared", "SamplerZ", "isg * isg * 0.5", "isg * 0.5", W, None),
    ("bytes_swapped", "SamplerZ", ".random_byte0(BerExp_rand0), .random_byte1(BerExp_rand1)", ".random_byte0(BerExp_rand1), .random_byte1(BerExp_rand0)", W, None),
    ("latency_depends_on_z0", "SamplerZ", [("reg                 b_start;", "reg                 b_start; reg [3:0] sd = 4'd0;"), ("if (rst_n && s_done) begin", "sd <= {sd[2:0], s_done};\n        if (rst_n && ((s_done && z0 < 2) || (sd[3] && z0 >= 2))) begin")], "", "latency_not_constant", None),
    ("missing_file", "SamplerZ", None, None, "missing_file", {"BerExp": "not_run"}),
]  # fmt: skip
HLS = [
    ("rcdt_wrong_digit", "BaseSampler", "8867391802663976", "8867391302663976", W, {"SamplerZ": OK}),
    ("rcdt_64_bits", "BaseSampler", 'ap_uint<72>("47667343854657281903")', "ap_uint<72>(10773855707528178671ULL)", W, None),
    ("less_or_equal", "BaseSampler", "random_bits < RCDT[i]", "random_bits <= RCDT[i]", W, None),
    ("state_between_calls", "ApproxExp", "uint64_t y = C[0];", "static uint64_t n = 0; uint64_t y = C[0] + (((n++ >> 3) & 1) << 30);", "state_between_calls", None),
    ("product_64_bits", "ApproxExp", "(ap_uint<128>)a * (ap_uint<128>)b", "a * b", W, None),
    ("compile_error", "ApproxExp", "return mul63(c, y);", "return mul63(c, y)", "compile_error", {"BaseSampler": OK, "BerExp": "compile_error"}),
    ("wrong_prototype", "ApproxExp", "uint64_t ApproxExp(double x, double ccs)", "uint64_t ApproxExp(double x, float ccs)", "compile_error", None),
    ("abort", "ApproxExp", "uint64_t y = C[0];", "uint64_t y = C[0]; if (x == 0.25) __builtin_trap();", "crash", None),
    ("rounds_instead_of_floor", "BerExp", "(int)(x * INV_LN2)", "(int)(x * INV_LN2 + 0.5)", W, None),
    ("one_byte_compare", "BerExp", ": (d1 < 0)", ": 0", W, None),
    ("unsigned_difference", "BerExp", "int d0 = (int)random_byte0 - z0", "unsigned d0 = random_byte0 - z0", W, None),
    ("no_clamp", "BerExp", "(s > 63) ? 63 : s", "s & 63", W, None),
    ("returns_minus_one", "BerExp", "? (d0 < 0) : (d1 < 0)", "? -(d0 < 0) : -(d1 < 0)", W, None),
    ("floor_toward_zero", "SamplerZ", "if ((double)fl > mu) fl--;", "", W, None),
    ("result_not_set", "SamplerZ", "*result = z + fl;", "", W, {"BerExp": OK}),
    ("low_precision", "SamplerZ", "double d = (double)z - r;", "float d = (float)z - (float)r;", W, None),
    ("missing_file", "BerExp", None, None, "missing_file", {"SamplerZ": "not_run"}),
]  # fmt: skip
# The simulators report this one at different steps.
EITHER = {
    "bad_timescale": {"compile_error", "elab_error"},
}


def quiet_run(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = run_harness.main(argv)
    top = [l.split("output folder: ")[1] for l in out.getvalue().splitlines() if "output folder: " in l][0]
    return rc, top, out.getvalue()


def mutant(a, tmp, flow, case):
    """Simulate one mutant directly (print capture is not thread-safe, so main() is not used here)."""
    name, module, old, new, want, others = case
    ext = {"hls": ".cpp", "rtl": ".v"}[flow]
    files = {f: read(os.path.join(GOOD[flow], f)) for f in os.listdir(GOOD[flow])}
    if new is None:
        return name, flow, None  # tested in the loop tests
    src = files[module + ext]
    for o, n in old if isinstance(old, list) else [(old, new)]:
        assert src.count(o) >= 1, "%s: text not found in %s" % (name, module)
        src = src.replace(o, n, 1)
    files[module + ext] = src
    opt = simulate.Options()
    opt.backend, opt.setup, opt.hls_include, opt.timeout, opt.cxx = (
        a.sim,
        a.setup,
        a.hls_include,
        a.timeout,
        a.cxx,
    )
    todo = [m for m in DESIGN.modules if m == module or m in (others or {})]
    res = simulate.simulate(DESIGN, flow, files, todo, os.path.join(tmp, flow + "_" + name), opt)
    bad = []
    for m, r in res.items():
        allowed = EITHER.get(name) if m == module and name in EITHER else {want if m == module else others[m]}
        if r["verdict"] not in allowed:
            bad.append("%s: %s, expected %s" % (m, r["verdict"], " or ".join(map(str, allowed))))
    return name, flow, bad


class FakeModel(http.server.BaseHTTPRequestHandler):
    """An OpenAI-compatible server on localhost. script: a list of status codes or answers."""

    script, seen = [], []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.seen.append((self.path, body))
        item = FakeModel.script.pop(0)
        code = item if isinstance(item, int) else 200
        ans = {"error": "x"} if code != 200 else {
            "choices": [{"message": {"content": item}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 2000},
        }  # fmt: skip
        data = json.dumps(ans).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def answer(folder, skip=()):
    return "\n\n".join(
        "File: %s\n```\n%s```" % (n, read(os.path.join(folder, n)))
        for n in sorted(os.listdir(folder))
        if n not in skip
    )


def loop_tests(a, tmp):
    """Tests of the whole program with quick RTL simulation. Yields (name, problem or None)."""
    base = ["--flow", "rtl", "--no-ip-doc", "--sim", "quick", "--out", os.path.join(tmp, "loop")]
    good = GOOD["rtl"]
    bad = os.path.join(tmp, "bad")
    shutil.copytree(good, bad)
    p = os.path.join(bad, "BerExp.v")
    text = read(p).replace("if (s_i > 63) s_i = 63;", "")
    with open(p, "w") as f:
        f.write(text)

    def check(name, cond, detail=""):
        return name, None if cond else (detail or "failed")

    rc, top, _ = quiet_run(base + ["--replay", bad, good])
    s = json.loads(read(os.path.join(top, "summary.json")))
    yield check(
        "wrong, then correct: passes in 2 calls", rc == 0 and len(s["runs"][0]["iterations"]) == 2, str(s)
    )
    prompt = read(os.path.join(top, "run_01", "iter_02", "prompt.txt"))
    level2 = read(DESIGN.file("prompts", "level2_rtl.txt")).strip()
    yield check(
        "second prompt: Level-2 text and log", prompt.startswith(level2) and "BerExp: wrong_output" in prompt
    )
    yield check(
        "second prompt: failing vector with intermediate values",
        "expected s=63" in prompt and "ApproxExp(r,ccs)=" in prompt,
    )
    lines = read(os.path.join(top, "results.csv")).splitlines()
    yield check("results.csv: one line per call", len(lines) == 3 and ",wrong_output," in lines[1])

    rc, top, _ = quiet_run(base + ["--feedback", "log", "--max-iters", "3", "--replay", bad])
    s = json.loads(read(os.path.join(top, "summary.json")))
    prompt = read(os.path.join(top, "run_01", "iter_02", "prompt.txt"))
    yield check(
        "log feedback: no Level-2 text; stops at --max-iters",
        rc == 1 and len(s["runs"][0]["iterations"]) == 3 and "common pitfalls" not in prompt,
    )
    rc, top, _ = quiet_run(base + ["--feedback", "none", "--replay", bad, good])
    s = json.loads(read(os.path.join(top, "summary.json")))
    yield check("no feedback: one call", rc == 1 and len(s["runs"][0]["iterations"]) == 1)

    for name, body, verdict in (
        ("answer without code", "I need more information.", "missing_file"),
        ("answer cut off inside a file", answer(good)[:-900], "missing_file"),
        ("answer without BerExp.v", answer(good, skip=("BerExp.v",)), "missing_file"),
    ):
        p = os.path.join(tmp, name.replace(" ", "_") + ".txt")
        with open(p, "w") as f:
            f.write(body)
        rc, top, _ = quiet_run(base + ["--max-iters", "1", "--replay", p])
        v = json.loads(read(os.path.join(top, "summary.json")))["runs"][0]["iterations"][0]
        yield check(name, verdict in v.values() and "pass" not in v.values(), str(v))

    given = os.path.join(tmp, "given")
    os.makedirs(given)
    shutil.copy(os.path.join(good, "ApproxExp.v"), given)
    p = os.path.join(tmp, "only_berexp")
    os.makedirs(p)
    shutil.copy(os.path.join(good, "BerExp.v"), p)
    rc, top, _ = quiet_run(base + ["--target", "BerExp", "--given", given, "--replay", p])
    prompt = read(os.path.join(top, "run_01", "iter_01", "prompt.txt"))
    yield check(
        "--given: submodule attached, not requested",
        rc == 0 and "=== Attached file: ApproxExp.v ===" in prompt and "already done" in prompt,
    )

    # Provider, retries, ledger, budget and call limit, with the fake server.
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["FAKE_KEY"] = "test"
    waits, real_sleep = [], run_harness.time.sleep
    api = [
        "--provider",
        "openai",
        "--model",
        "fake/model:1",
        "--key-env",
        "FAKE_KEY",
        "--base-url",
        "http://127.0.0.1:%d/v1" % srv.server_port,
    ]

    def api_run(script, extra, out):
        FakeModel.script, FakeModel.seen = list(script), []
        run_harness.time.sleep = waits.append
        try:
            return quiet_run(base[:-1] + [os.path.join(tmp, out)] + api + extra)
        finally:
            run_harness.time.sleep = real_sleep

    paid = ["--price-in", "1", "--price-out", "10", "--budget-usd", "5"]
    rc, top, _ = api_run([429, 503, answer(bad), answer(good)], paid, "api1")
    led = read(os.path.join(tmp, "api1", "ledger.jsonl")).splitlines()
    yield check(
        "retries after 429 and 503, then passes",
        rc == 0 and waits[:2] == [60, 120] and len(led) == 2,
        "%s %s" % (waits, led),
    )
    yield check("ledger: cost of each call", abs(json.loads(led[0])["usd"] - 0.021) < 1e-9, led[0])
    roles = [m["role"] for m in FakeModel.seen[-1][1]["messages"]]
    yield check("second call: whole conversation", roles == ["user", "assistant", "user"], str(roles))
    rc, top, out = api_run([401, answer(good)], paid, "api2")
    yield check(
        "no retry after 401",
        rc == 1
        and len(FakeModel.seen) == 1
        and "test" not in read(os.path.join(top, "args.json")).replace("tests", ""),
    )
    rc, top, out = api_run(
        [answer(good)], ["--price-in", "1", "--price-out", "10", "--budget-usd", "0.5"], "api3"
    )
    yield check(
        "budget: no call when the worst case is too high", rc == 1 and not FakeModel.seen and "budget" in out
    )
    rc, top, out = api_run([answer(bad)] * 5, paid + ["--max-calls", "2", "--runs", "3"], "api4")
    yield check("--max-calls", len(FakeModel.seen) == 2 and "max_calls" in out)
    srv.shutdown()

    # The model must never see a testbench: no line of one may be in any prompt.
    secret = set()
    for m in DESIGN.modules:
        for flow in ("rtl", "hls"):
            _, t = simulate.testbench.write(m, DESIGN.modules[m], DESIGN.vectors(m, 1), flow, "token")
            secret.update(l.strip() for l in t.splitlines() if len(l.strip()) > 25)
    leaks, n = [], 0
    for p in glob.glob(os.path.join(tmp, "**", "prompt.txt"), recursive=True) + glob.glob(
        os.path.join(tmp, "**", "feedback.log"), recursive=True
    ):
        n += 1
        leaks += [(p, l) for l in read(p).splitlines() if l.strip() in secret]
    yield check("no testbench text in %d prompts and logs" % n, not leaks and n > 10, str(leaks[:2]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", choices=["quick", "xilinx"], default="quick")
    ap.add_argument("--setup", default="", help="shell command that makes the Xilinx tools available")
    ap.add_argument(
        "--hls-include", default=os.environ.get("HLS_INCLUDE", ""), help="folder with ap_int.h (quick HLS)"
    )
    ap.add_argument("--cxx", default="c++", help="C++ compiler (quick HLS)")
    ap.add_argument("--jobs", type=int, default=4, help="simulations at the same time (default 4)")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--only", help="only the mutants whose name contains this text")
    ap.add_argument("--flow", choices=["hls", "rtl"], help="only this flow")
    a = ap.parse_args()
    flows = [a.flow] if a.flow else ["rtl"] + (["hls"] if a.sim == "xilinx" or a.hls_include else [])
    if "hls" not in flows:
        print("HLS mutants are skipped (give --hls-include or --sim xilinx).")
    cases = [
        (f, c)
        for f in flows
        for c in [("good", m, "", "", OK, None) for m in DESIGN.modules] + (RTL if f == "rtl" else HLS)
    ]
    cases = [(f, c) for f, c in cases if c[3] is not None and (not a.only or a.only in c[0])]
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
            jobs = [
                pool.submit(mutant, a, os.path.join(tmp, "m%d" % i), f, c) for i, (f, c) in enumerate(cases)
            ]
            for (f, c), j in zip(cases, jobs):
                try:
                    _, _, bad = j.result()
                except Exception as e:
                    bad = ["%s: %s" % (type(e).__name__, e)]
                failed += bool(bad)
                print(
                    "%-4s %s %-12s %s%s"
                    % ("FAIL" if bad else "ok", f, c[1], c[0], "  -> " + "; ".join(bad) if bad else ""),
                    flush=True,
                )
        total = len(cases)
        if not a.only and shutil.which("iverilog"):
            for name, problem in loop_tests(a, tmp):
                total += 1
                failed += problem is not None
                print(
                    "%-4s loop %s%s"
                    % ("FAIL" if problem else "ok", name, "  -> " + problem[:600] if problem else ""),
                    flush=True,
                )
    print("%d tests, %d failed -> %s" % (total, failed, "FAIL" if failed else "PASS"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
