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
import socket
import socketserver
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import run_harness  # noqa: E402
from llmhls import checks, extract, simulate  # noqa: E402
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


class LocalServer(http.server.ThreadingHTTPServer):
    """Without the host name lookup of HTTPServer, which can make macOS ask for access to the local network."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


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
            "usage": {"prompt_tokens": 1000, "completion_tokens": 2000, "credits_used": 30},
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
    log = "INFO: /home/jdoe/x/a.cpp (jdoe@pc7.lab.org, host pc7) jdoe_tb jdoes 12pc7 user 'jdoe'"
    want = "INFO: /home/user/x/a.cpp (user@host, host host) user_tb jdoes 12pc7 user 'user'"
    got = simulate.anonymous(log, "/home/jdoe", "jdoe", ["pc7.lab.org", "pc7"])
    yield check("log clean-up: home folder, user name, computer name", got == want, got)
    names = [os.path.expanduser("~"), socket.gethostname()]
    real, simulate.feedback_log = simulate.feedback_log, lambda res: real(res) + "Running on %s in %s\n" % (names[1], names[0])
    try:
        _, top, _ = quiet_run(base + ["--replay", bad, good])
    finally:
        simulate.feedback_log = real
    texts = [read(os.path.join(top, "run_01", *f)) for f in (("iter_01", "feedback.log"), ("iter_02", "prompt.txt"))]
    yield check(
        "log clean-up: used for the feedback and the next prompt",
        all("Running on host in /home/user" in t and not any(n in t for n in names) for t in texts),
    )
    yield check("no extra log by default", "constants.log" not in prompt)
    rc, top, _ = quiet_run(base + ["--extra-log", "constants", "--replay", bad, good])
    prompt = read(os.path.join(top, "run_01", "iter_02", "prompt.txt"))
    body = read(os.path.join(top, "run_01", "iter_01", "constants.log"))
    yield check(
        "--extra-log: separate file after the simulation log, Level-2 text unchanged",
        rc == 0
        and prompt.startswith(level2)
        and prompt.endswith("\n=== Attached file: constants.log ===\n" + body)
        and body not in read(os.path.join(top, "run_01", "iter_01", "feedback.log")),
    )
    sample = {
        "a.v": "// 64'h3FE0000000000000\nx = 64'h3FC34F22_BA087F86; y = 72'd3024686241123004913666; z = 8'hFF;\n"
        "w = 64'hA3F7F42ED3AC391802; v = 3024686241123004913666;",
        "b.cpp": 'ap_uint<72> t("3024686241123004913666", 10), u("0xA3F7F42ED3AC391802");\nc = 0x3FE62E42FEFA39EFULL; d = 3.5;',
    }
    rows = checks.constants(sample).splitlines()[2:]
    want = [
        "a.v:2: 64'h3FC34F22_BA087F86 = 4594945467768274822, as an IEEE 754 double 0.1508525284161772",
        "a.v:2: 72'd3024686241123004913666 = 0xA3F7F42ED3AC391802",
        "a.v:3: 64'hA3F7F42ED3AC391802 = 3024686241123004913666, does not fit in 64 bits",
        "a.v:3: 3024686241123004913666 = 0xA3F7F42ED3AC391802",
        'b.cpp:1: "3024686241123004913666", 10 = 0xA3F7F42ED3AC391802',
        'b.cpp:1: "0xA3F7F42ED3AC391802" = 3024686241123004913666',
        "b.cpp:2: 0x3FE62E42FEFA39EFULL = 4604418534313441775, as an IEEE 754 double 0.6931471805599453",
    ]
    want[0] = want[0].replace("4594945467768274822", str(0x3FC34F22BA087F86))
    want[6] = want[6].replace("4604418534313441775", str(0x3FE62E42FEFA39EF))
    yield check("constants log: conversions, widths and comments", rows == want, str(rows))
    spec = DESIGN.specification("rtl", DESIGN.targets["SamplerZ"])
    cases = (  # literal, expected note
        ("64'h3FC34F22BA087F86", checks.NOTE),  # 1/(2 sigma_max^2) with wrong digits
        ("64'h3FC34F8BC183BBC2", ""),
        ("64'h3FE62E42FEFA39F0", checks.NOTE),  # ln(2), one unit in the last place too high
        ("64'h3FE62E42FEFA39EF", ""),
        ("64'h3FE0000000000000", ""),
        ("64'h3FF0000000000000", ""),
        ("72'hA3F84A2A2E805FEA", checks.ABSENT),  # RCDT[0] with missing digits
        ("72'hA3F7F42ED3AC391802", ""),
        ("72'd3024686241123004913666", ""),
        ("64'hFFFFFFFFFFFFFFFF", ""),
        ("64'h8000000000000000", ""),
    )
    log = checks.constants({"a.v": "\n".join("x = %s;" % c for c, _ in cases)}, spec).splitlines()[2:]
    wrong = [l for l, (_, n) in zip(log, cases) if (" -> " + l.partition(" -> ")[2] if " -> " in l else "") != n]
    yield check("constants log: notes", len(log) == len(cases) and not wrong, str(wrong or log))
    names = DESIGN.expected("rtl", DESIGN.modules)
    fenced = extract.extract_files(answer(good), names)
    bare = "".join("File: %s\n%s" % (n, t) for n, t in fenced.items())
    yield check("answer without code blocks: all files found", extract.extract_files(bare + "```", names) == fenced)
    yield check("answer without code blocks: not cut off", not run_harness.cut_off(bare + "\n```", "end_turn"))
    half = extract.extract_files(bare[: bare.rindex("endmodule")], names)
    yield check("answer without code blocks: unfinished file dropped", len(half) == len(fenced) - 1, str(list(half)))
    code = {
        "a.v": "x = `DOUBLE(0.15086504887537272); y = DOUBLE( -1.5e0 ); u = MY_DOUBLE(2); // `DOUBLE(z)\n`define DOUBLE(a) a\nw = `DOUBLE(1.0/3.0);",
        "b.cpp": "DOUBLE(1.0)",
    }
    new, notes = extract.convert_doubles(code)
    yield check(
        "DOUBLE: converted, comments and C++ unchanged",
        new["a.v"] == "x = 64'h3FC34F8BC183BBC2; y = 64'hBFF8000000000000; u = MY_DOUBLE(2); // `DOUBLE(z)\n\nw = `DOUBLE(1.0/3.0);"
        and new["b.cpp"] == code["b.cpp"],
        str(new),
    )
    yield check(
        "DOUBLE: messages", len(notes) == 2 and "a.v:2:" in notes[0] and "a.v:3:" in notes[1], str(notes)
    )
    macro = os.path.join(tmp, "macro")
    shutil.copytree(good, macro)
    p = os.path.join(macro, "BerExp.v")
    text = read(p)
    text2 = text.replace("s_i * LN2", "s_i * $bitstoreal(DOUBLE(0.6931471805599453))")
    with open(p, "w") as f:
        f.write(text2)
    rc, top, _ = quiet_run(base + ["--target", "BerExp", "--replay", macro])
    yield check("DOUBLE: a design that uses it passes", text2 != text and rc == 0)
    right = [
        "3FC34F8BC183BBC2",
        "0.15086504887537272",
        "A3F7F42ED3AC391802",
        "3024686241123004913666",
    ]
    text = checks.constants({"a.v": "x = 64'h3FC34F22BA087F86; y = 72'hA3F84A2A2E805FEA;"}, spec)
    yield check("constants log: no expected value", not any(r.lower() in text.lower() for r in right), text)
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
    srv = LocalServer(("127.0.0.1", 0), FakeModel)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["FAKE_KEY"] = "fake-key-91f3"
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
        and "fake-key-91f3" not in read(os.path.join(top, "args.json")),
    )
    rc, top, out = api_run(
        [answer(good)], ["--price-in", "1", "--price-out", "10", "--budget-usd", "0.5"], "api3"
    )
    yield check(
        "budget: no call when the worst case is too high", rc == 1 and not FakeModel.seen and "budget" in out
    )
    rc, top, out = api_run([answer(bad)] * 5, paid + ["--max-calls", "2", "--runs", "3"], "api4")
    yield check("--max-calls", len(FakeModel.seen) == 2 and "max_calls" in out)
    rc, top, out = api_run([answer(good)[:-900], answer(good)], paid, "api5")
    yield check("cut-off answer: no second call", len(FakeModel.seen) == 1 and "stopped: cut_off" in out, out)
    rc, top, out = api_run([answer(bad), answer(good)], paid + ["--max-credit-rate", "1000"], "api6")
    yield check("--max-credit-rate: stops", len(FakeModel.seen) == 1 and "stopped: credit_rate" in out, out)
    rc, top, out = api_run([answer(bad), answer(good)], paid + ["--max-credit-rate", "1500"], "api7")
    yield check("--max-credit-rate: goes on below the limit", rc == 0 and len(FakeModel.seen) == 2, out)
    for word, calls in (("continue", 2), ("stop", 1)):
        real_wait = run_harness.wait_for_user

        def wait(top):
            with open(os.path.join(top, word), "w"):
                return real_wait(top)

        run_harness.wait_for_user = wait
        try:
            rc, top, out = api_run([answer(bad), answer(good)], paid + ["--pause"], "api_" + word)
        finally:
            run_harness.wait_for_user = real_wait
        yield check("--pause: " + word, len(FakeModel.seen) == calls and "PAUSED" in out, out)
    # Several kinds of feedback from the same first answer.
    rc, start, _ = api_run([answer(bad)], paid + ["--feedback", "none"], "share")
    rc, top, out = api_run([answer(good)], paid + ["--feedback", "log", "--start-from", start], "share")
    sent = FakeModel.seen[0][1]["messages"]
    led = read(os.path.join(tmp, "share", "ledger.jsonl")).splitlines()
    yield check(
        "--start-from: one new call after the saved answer",
        rc == 0 and len(FakeModel.seen) == 1 and sent[1]["content"] == answer(bad) and len(led) == 2,
        out,
    )
    logs = [read(os.path.join(d, "run_01", "iter_01", "feedback.log")) for d in (start, top)]
    yield check("--start-from: same log as the first simulation", logs[0] == logs[1] and logs[0] in sent[2]["content"])
    rc, start, _ = api_run([answer(good)], paid + ["--feedback", "none"], "share2")
    rc, top, out = api_run([], paid + ["--start-from", start], "share2")
    yield check("--start-from: no call if the first answer passed", rc == 0 and not FakeModel.seen, out)
    try:
        api_run([], paid + ["--start-from", start, "--target", "BerExp"], "share2")
        refused = False
    except SystemExit:
        refused = True
    yield check("--start-from: refuses another first prompt", refused)
    rc, top, out = api_run([503] * 5 + [answer(good)], paid + ["--retries", "5"], "api8")
    yield check("--retries", rc == 0 and len(FakeModel.seen) == 6, out)
    srv.shutdown()

    a2 = run_harness.parse(
        base + ["--provider", "gemini", "--model", "m", "--price-in", "1", "--price-out", "6"]
        + ["--price-cached", "0.2", "--long-prompt", "200000", "2", "1.5"]
    )  # fmt: skip
    costs = [run_harness.cost_usd(a2, *x) for x in ((100000, 60000, 40000), (210000, 100000, 40000))]
    yield check("cost: cached tokens and long prompts", [round(c, 6) for c in costs] == [0.292, 0.62], str(costs))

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
