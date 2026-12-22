#!/usr/bin/env python3
"""Check the golden model of designs/falcon_samplerz against independent sources.

  python3 tests/test_model.py            # Table 3.2 of the specification, then the Falcon reference C code
  python3 tests/test_model.py --n 200000 # more random inputs for the comparison with the C code

The second part needs a C compiler (cc). It compiles designs/falcon_samplerz/reference_c/SamplerZ.c with a
PRNG that returns given bytes, and compares every subroutine on random inputs and on the harness's vectors.
"""

import argparse
import math
import os
import random
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "designs", "falcon_samplerz")
sys.path.insert(0, DESIGN)
import model as m  # noqa: E402

DRIVER = r"""
#include <stdio.h>
#include <string.h>
#include "%s"
static unsigned char buf[16]; static int pos;
uint64_t prng_get_u64(prng *p) { uint64_t v = 0; (void)p; for (int i = 0; i < 8; i++) v |= (uint64_t)buf[pos++] << (8 * i); return v; }
unsigned prng_get_u8(prng *p) { (void)p; return pos < 16 ? buf[pos++] : 255; }
static double d(uint64_t b) { double v; memcpy(&v, &b, 8); return v; }
int main(void) {
    char k; unsigned long long a, b, c, e; prng p;
    while (scanf(" %%c %%llx %%llx %%llx %%llx", &k, &a, &b, &c, &e) == 5) {
        memset(buf, 255, sizeof buf); pos = 0;
        if (k == 'B') { for (int i = 0; i < 8; i++) buf[i] = (unsigned char)(a >> (8 * i)); buf[8] = (unsigned char)b;
                        printf("%%d\n", gaussian0_sampler(&p)); }
        if (k == 'A') printf("%%llu\n", (unsigned long long)fpr_expm_p63(FPR(d(a)), FPR(d(b))));
        if (k == 'E') { buf[0] = (unsigned char)c; buf[1] = (unsigned char)e; printf("%%d\n", BerExp(&p, FPR(d(a)), FPR(d(b)))); }
    }
    return 0;
}
"""


def table_3_2():
    bad = 0
    rows = m.kat("falcon_table_3_2.csv")
    for k in rows:
        mu, isigma, rb = float(k["mu"]), 1.0 / float(k["sigma"]), list(bytes.fromhex(k["randombytes"]))
        res = None
        while res is None:
            # BaseSampler reads its 9 bytes most significant first in the specification's test vectors.
            u, b, rb = int.from_bytes(bytes(rb[:9]), "big"), rb[9], rb[10:]
            z, x, ccs = m.trial(mu, isigma, 1.277833697, u, b)
            t, n = m.ber_z(x, ccs), 1
            while rb[n - 1] == (t >> (64 - 8 * n)) & 0xFF and n < 8:
                n += 1
            if m.compare(t, rb[:n]):
                res = z + math.floor(mu)
            rb = rb[n:]
        bad += res != int(k["z"]) or bool(rb)
    print(
        "Table 3.2: %d of %d lines match (output and number of random bytes)" % (len(rows) - bad, len(rows))
    )
    return bad


def reference_c(n):
    rng = random.Random(1)
    q, want = [], []

    def add(kind, a, b, c, e, w):
        q.append("%s %x %x %x %x" % (kind, a, b, c, e))
        want.append((kind, w))

    lo = m.SIGMA_MIN[512] / m.SIGMA_MAX
    for v in m.vectors("BaseSampler", 7):
        u = v["in"]["random_bits"]
        add("B", u & m.M64, u >> 64, 0, 0, v["out"]["z0"])
    for v in m.vectors("ApproxExp", 7):
        add("A", v["in"]["x"], v["in"]["ccs"], 0, 0, v["out"]["result"])
    for v in m.vectors("BerExp", 7):
        i = v["in"]
        add("E", i["x"], i["ccs"], i["random_byte0"], i["random_byte1"], v["out"]["result"])
    for v in m.vectors("SamplerZ", 7):
        i = v["in"]
        _, x, ccs = m.trial(
            m.h2d(i["mu"]), m.h2d(i["isigma"]), m.h2d(i["sigma_min"]), i["BaseSampler_rand"], i["b_rand"]
        )
        add("E", m.d2h(x), m.d2h(ccs), i["BerExp_rand0"], i["BerExp_rand1"], v["out"]["valid"])
    for _ in range(n):
        u = m.u_for(rng, min(18, int(rng.expovariate(0.4))))
        add("B", u & m.M64, u >> 64, 0, 0, m.base_sampler(u))
        x, c = rng.uniform(0, m.LN2), rng.uniform(lo, 1)
        add("A", m.d2h(x), m.d2h(c), 0, 0, m.approx_exp(x, c))
        x = rng.expovariate(0.5)
        if m.safe(x, c):
            b0, b1, _ = rng.choice(m.around(m.ber_z(x, c)))
            add("E", m.d2h(x), m.d2h(c), b0, b1, m.ber_exp(b0, b1, x, c))
    with tempfile.TemporaryDirectory() as t:
        with open(os.path.join(t, "t.c"), "w") as f:
            f.write(DRIVER % os.path.join(DESIGN, "reference_c", "SamplerZ.c"))
        subprocess.run(
            ["cc", "-O2", "-w", "-ffp-contract=off", "-o", t + "/t", t + "/t.c", "-lm"], check=True
        )
        got = subprocess.run(
            [t + "/t"], input="\n".join(q) + "\n", stdout=subprocess.PIPE, text=True, check=True
        )
    got = [int(x) for x in got.stdout.split()]
    assert len(got) == len(want), "the C program returned %d of %d results" % (len(got), len(want))
    bad, worst = {"B": 0, "A": 0, "E": 0}, 0
    count = {k: sum(w[0] == k for w in want) for k in bad}
    for g, (kind, w) in zip(got, want):
        if kind == "A":
            worst = max(worst, abs(g - w))
        else:
            bad[kind] += g != w
    print("Reference C, BaseSampler: %d of %d equal" % (count["B"] - bad["B"], count["B"]))
    print("Reference C, BerExp:      %d of %d equal" % (count["E"] - bad["E"], count["E"]))
    print(
        "Reference C, ApproxExp:   largest difference %d over %d inputs (scaled by 2^63)"
        % (worst, count["A"])
    )
    return bad["B"] + bad["E"] + (worst > 4096)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=20000, help="random inputs per function (default 20000)")
    a = ap.parse_args()
    bad = table_3_2() + reference_c(a.n)
    print("test_model -> %s" % ("FAIL" if bad else "PASS"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
