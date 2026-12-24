#!/usr/bin/env python3
"""Tests of the ML-KEM design. No model is called.

  python3 tests/test_mlkem.py                                                    # g++ or clang, and Icarus Verilog
  python3 tests/test_mlkem.py --sim xilinx --setup "module load xilinx/2023.2" --jobs 1    # with the real tools

1. The golden model against the definition of the transform, polynomial multiplication and the reference C code.
2. Known-good designs (tests/good_mlkem) and the same designs with one bug each: every verdict must be as expected.
"""

import argparse
import concurrent.futures
import os
import random
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from llmhls import simulate  # noqa: E402
from llmhls.design import Design, read  # noqa: E402

DESIGN = Design(os.path.join(ROOT, "designs", "mlkem_ntt"))
GOOD = {f: os.path.join(ROOT, "tests", "good_mlkem", f) for f in ("hls", "rtl")}
M = DESIGN.model
W = "wrong_output"
ZW = "f_wdata_a <= x; f_wdata_b <= y; f_we_a <= 1'b1; f_we_b <= 1'b1; st <= NEXT;"

# name, module with the bug, [(old text, new text)], expected verdict
RTL = [
    ("no_correction", "ModMul", [("(d >= 25'd3329) ? d - 25'd3329 : d", "d")], W),
    ("correction_greater", "ModMul", [("d >= 25'd3329", "d > 25'd3329")], "pass"),  # q is prime, so d = q never occurs
    ("barrett_constant", "ModMul", [("13'd5039", "13'd5029")], W),
    ("product_23_bits", "ModMul", [("p1 <= a * b", "p1 <= {1'b0, 23'(a * b)}")], W),
    ("add_12_bits", "Butterfly", [("reg [12:0] s;\n        begin s = x + y;", "reg [11:0] s;\n        begin s = x + y;")], W),
    ("add_equal_q", "Butterfly", [("s >= 13'd3329", "s > 13'd3329")], W),
    ("sub_order", "Butterfly", [("sub(b, a) : b", "sub(a, b) : b")], W),
    ("inverse_ignored", "Butterfly", [("m_b <= inverse ? sub(b, a) : b", "m_b <= b")], W),
    ("latency_depends_on_mode", "Butterfly", [("reg         m_start;", "reg         m_start, d1;"), ("done <= m_done;", "d1 <= m_done; done <= inverse ? d1 : m_done;")], "latency_not_constant"),
    ("zeta_index", "NTT", [("(8'd1 << layer) + block", "(8'd1 << layer) + block - 8'd1")], W),
    ("zeta_digit", "NTT", [("7'd77: rom = 12'd", "7'd77: rom = 12'd1")], W),
    ("one_layer_missing", "NTT", [("layer == 3'd6", "layer == 3'd5")], W),
    ("ram_latency_ignored", "NTT", [("zeta <= rom(zi); st <= READ;", "zeta <= rom(zi); st <= CALC;")], W + " or x_output"),
    ("we_stays_high", "NTT", [("f_we_a <= 1'b0; f_we_b <= 1'b0;", "if (st == ADDR) begin f_we_a <= 1'b0; f_we_b <= 1'b0; end")], W + " or protocol_error"),
    ("write_collision", "NTT", [("f_addr_b <= j + (8'd1 << s);", "f_addr_b <= (k == 8'd127) ? j : j + (8'd1 << s);")], "x_output"),
    ("faster_done", "NTT", [("st <= (k == 8'd127 && layer == 3'd6) ? LAST", "done <= (k == 8'd127 && layer == 3'd6); st <= (k == 8'd127 && layer == 3'd6) ? IDLE")], "pass"),
    ("done_with_last_write", "NTT", [(ZW, ZW + " if (k == 8'd127 && layer == 3'd6) begin done <= 1'b1; st <= IDLE; end")], "x_output or wrong_output or protocol_error"),
    ("reset_ignored", "NTT", [("if (!rst_n) st <= IDLE;\n        else case", "case"), ("reg  [3:0]  st;", "reg  [3:0]  st = 0;")], "timeout or protocol_error"),  # waits for the butterfly, which was reset
    ("latency_depends_on_data", "NTT", [("if (b_done) begin", "if (b_done && zeta == 12'd1729 && y == 12'd0 && !f_we_b && a != 0) st <= 4'd12; else if (b_done || st == 4'd12) begin"), ("            WAIT:", "            4'd12: st <= WAIT2;\n            WAIT2: begin " + ZW + " end\n            WAIT:"), ("LAST = 6", "LAST = 6, WAIT2 = 13")], "latency_not_constant"),
    ("no_scaling", "INTT", [("layer == 3'd6) ? SADR", "layer == 3'd6) ? LAST")], W),
    ("scale_constant", "INTT", [("12'd3303", "12'd3302")], W),
    ("scaling_one_short", "INTT", [("k == 8'd255", "k == 8'd254")], W),
    ("zeta_order", "INTT", [("(8'd128 >> layer) - 8'd1 - block", "(8'd64 >> layer) + block")], W),
    ("montgomery_factor", "INTT", [("12'd3303", "12'd1441")], W),  # 2^32 / 128 mod q, as in Montgomery code
    ("no_done", "INTT", [("LAST: begin done <= 1'b1;", "LAST: begin")], "timeout"),
    ("missing_submodule", "INTT", [("Butterfly u_bf", "Butterfly2 u_bf")], "elab_error"),
]  # fmt: skip
HLS = [
    ("no_correction", "ModMul", [("r >= 3329 ? r - 3329 : r", "r")], W),
    ("product_16_bits", "ModMul", [("(uint32_t)a * b", "(uint16_t)(a * b)")], W),
    ("not_reduced", "Butterfly", [("(a + t) % Q", "a + t")], W),
    ("negative_difference", "Butterfly", [("(a + Q - t) % Q", "(a - t) % Q")], W),
    ("state_between_calls", "NTT", [("    for (int l = 0;", "    static int n = 0;\n    if (n++ % 3 == 2) f[0] ^= 1;\n    for (int l = 0;")], "state_between_calls"),
    ("one_layer_missing", "NTT", [("l < 7", "l < 6")], W),
    ("normal_order_zetas", "NTT", [("zetas[(1 << l) + block]", "zetas[(k * 5 + l) & 127]")], W),
    ("no_scaling", "INTT", [("f[j] = ModMul(f[j], 3303);", ";")], W),
    ("montgomery_factor", "INTT", [("3303", "1441")], W),
    ("compile_error", "INTT", [("3303);", "3303)")], "compile_error"),
]  # fmt: skip


def remainder(f, c):
    """f modulo X^2 - c."""
    a = b = 0
    for k in range(127, -1, -1):
        a, b = (a * c + f[2 * k]) % M.Q, (b * c + f[2 * k + 1]) % M.Q
    return a, b


def model_tests():
    rng = random.Random(1)
    poly = lambda: [rng.randrange(M.Q) for _ in range(M.N)]
    roots = [pow(M.ZETA, 2 * M.bitrev7(i) + 1, M.Q) for i in range(128)]
    ok = all(
        [M.ntt(f)[2 * i + d] for i in range(128) for d in (0, 1)] == [x for c in roots for x in remainder(f, c)]
        for f in [poly() for _ in range(50)]
    )
    yield "NTT equals its definition (50 polynomials)", ok
    yield "INTT inverts NTT (200 polynomials)", all(M.intt(M.ntt(f)) == f for f in [poly() for _ in range(200)])
    ok = True
    for _ in range(5):
        f, g = poly(), poly()
        want = [0] * M.N
        for i in range(M.N):
            for j in range(M.N):
                want[(i + j) % M.N] += f[i] * g[j] * (1 if i + j < M.N else -1)
        a, b, h = M.ntt(f), M.ntt(g), []
        for i, c in enumerate(roots):
            (a0, a1), (b0, b1) = a[2 * i : 2 * i + 2], b[2 * i : 2 * i + 2]
            h += [(a0 * b0 + a1 * b1 * c) % M.Q, (a0 * b1 + a1 * b0) % M.Q]
        ok = ok and M.intt(h) == [x % M.Q for x in want]
    yield "product through the NTT equals the schoolbook product modulo X^256 + 1", ok
    text = read(DESIGN.file("algorithms", "constants.tex"))
    table = [int(x) for x in text[text.index("z = [") + 5 : text.rindex("]")].split(",")]
    yield "table in constants.tex", table == M.ZETAS
    with tempfile.TemporaryDirectory() as tmp:
        exe = os.path.join(tmp, "ref")
        with open(exe + ".c", "w") as f:
            f.write('#include "%s"\n#include <stdio.h>\n' % DESIGN.file("reference_c", "ntt.c"))
            f.write("int main(void) { uint16_t f[256], g[256]; int x;\n")
            f.write("while (scanf(\"%d\", &x) == 1) { f[0] = g[0] = x; for (int i = 1; i < 256; i++) { scanf(\"%d\", &x); f[i] = g[i] = x; }\n")
            f.write('NTT(f); INTT(g); for (int i = 0; i < 256; i++) printf("%d ", f[i]); for (int i = 0; i < 256; i++) printf("%d ", g[i]); printf("\\n"); } }\n')
        subprocess.run(["cc", "-O1", "-o", exe, exe + ".c"], check=True)
        polys = [poly() for _ in range(300)] + [v["mem"]["f"][0] for v in DESIGN.vectors("NTT", 1)]
        out = subprocess.run([exe], input="\n".join(" ".join(map(str, p)) for p in polys), text=True, capture_output=True)
        got = [list(map(int, l.split())) for l in out.stdout.splitlines()]
        yield "reference C code (%d polynomials)" % len(polys), got == [M.ntt(p) + M.intt(p) for p in polys]
    falcon = os.path.join(ROOT, "designs", "falcon_samplerz", "prompts")
    same = ["level2_hls", "level2_rtl", "log_only_hls", "log_only_rtl", "return_format_hls", "return_format_rtl"]
    yield "Level-2 prompts are those of the SamplerZ design", all(
        read(os.path.join(falcon, n + ".txt")) == read(DESIGN.file("prompts", n + ".txt")) for n in same
    )


def design_test(a, tmp, flow, case):
    name, module, edits, want = case
    files = {f: read(os.path.join(GOOD[flow], f)) for f in os.listdir(GOOD[flow])}
    n = module + {"hls": ".cpp", "rtl": ".v"}[flow]
    for old, new in edits:
        assert old in files[n], "%s: text not found: %s" % (name, old)
        files[n] = files[n].replace(old, new, 1)
    opt = simulate.Options()
    opt.backend, opt.setup, opt.timeout = a.sim, a.setup, a.timeout
    r = simulate.simulate(DESIGN, flow, files, [module], tmp, opt)[module]
    return None if r["verdict"] in want.split(" or ") else "%s, expected %s" % (r["verdict"], want)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", choices=["quick", "xilinx"], default="quick")
    ap.add_argument("--setup", default="", help="shell command that makes the Xilinx tools available")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--only", default="", help="only the designs whose name contains this text")
    ap.add_argument("--flow", choices=["hls", "rtl"], help="only this flow")
    a = ap.parse_args()
    total = failed = 0

    def report(name, problem):
        nonlocal total, failed
        total, failed = total + 1, failed + bool(problem)
        print("%-4s %s%s" % ("FAIL" if problem else "ok", name, "  -> " + problem if problem else ""), flush=True)

    for name, ok in model_tests():
        report("model " + name, None if ok else "failed")
    cases = [
        (f, c)
        for f in ([a.flow] if a.flow else ["rtl", "hls"])
        for c in [("good", m, [], "pass") for m in DESIGN.modules] + (RTL if f == "rtl" else HLS)
        if a.only in c[0]
    ]
    with tempfile.TemporaryDirectory() as tmp, concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        jobs = [pool.submit(design_test, a, os.path.join(tmp, str(i)), f, c) for i, (f, c) in enumerate(cases)]
        for (f, c), j in zip(cases, jobs):
            try:
                problem = j.result()
            except Exception as e:
                problem = "%s: %s" % (type(e).__name__, e)
            report("%s %-9s %s" % (f, c[1], c[0]), problem)
    print("%d tests, %d failed -> %s" % (total, failed, "FAIL" if failed else "PASS"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
