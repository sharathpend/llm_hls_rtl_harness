#!/usr/bin/env python3
"""Check that the strict vectors do not reject a correct design.

  python3 tests/test_fairness.py            # 200 seeds, about 10 s

Correct designs differ in the order of their floating-point operations, in their constants (rounded to double)
and in the last bits of ApproxExp. This script computes every BerExp and SamplerZ vector with such variants and
with ApproxExp off by the full tolerance, and expects the same outputs.
"""

import argparse
import itertools
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "designs", "falcon_samplerz"))
import model as m  # noqa: E402

X = [
    lambda d, i, z0: (d * d) * (i * i * 0.5) - (z0 * z0) * m.INV_2SQRSIGMA0,
    lambda d, i, z0: (d * i) * (d * i) * 0.5 - (z0 * z0) * m.INV_2SQRSIGMA0,
    lambda d, i, z0: 0.5 * (((d * d) * i) * i) - (z0 * z0) / (2 * 1.8205 * 1.8205),
    lambda d, i, z0: (d * d) / (2 * (1 / i) * (1 / i)) - ((z0 / 1.8205) * (z0 / 1.8205)) * 0.5,
]
S = [lambda x: int(x / m.LN2), lambda x: int(x * 1.4426950408889634)]


def ber(b0, b1, x, ccs, fs, err):
    s = fs(x)
    y = m.approx_exp(x - s * m.LN2, ccs) + err
    return m.compare(max(2 * y - 1, 0) >> min(s, 63), (b0, b1))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=int, default=200, help="number of seeds (default 200)")
    a = ap.parse_args()
    n, bad = 0, {}
    for seed in range(a.seeds):
        for v in m.vectors("BerExp", seed):
            i = v["in"]
            x, c = m.h2d(i["x"]), m.h2d(i["ccs"])
            for fs, err in itertools.product(S, (-4096, 4096)):
                n += 1
                if x > 0 and ber(i["random_byte0"], i["random_byte1"], x, c, fs, err) != v["out"]["result"]:
                    bad[v["group"]] = bad.get(v["group"], 0) + 1
        for v in m.vectors("SamplerZ", seed):
            i = v["in"]
            mu, isg = m.h2d(i["mu"]), m.h2d(i["isigma"])
            z0, b = m.base_sampler(i["BaseSampler_rand"]), i["b_rand"] & 1
            z, c = b + (2 * b - 1) * z0, m.h2d(i["sigma_min"]) * isg
            for fx, fs, err in itertools.product(X, S, (-4096, 4096)):
                n += 1
                x = fx(z - (mu - math.floor(mu)), isg, z0)
                if ber(i["BerExp_rand0"], i["BerExp_rand1"], max(x, 0.0), c, fs, err) != v["out"]["valid"]:
                    bad[v["group"]] = bad.get(v["group"], 0) + 1
    print("%d comparisons, differences per group: %s" % (n, bad or "none"))
    print("test_fairness -> %s" % ("FAIL" if bad else "PASS"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
