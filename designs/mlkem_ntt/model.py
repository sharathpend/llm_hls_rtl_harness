"""Golden model of the ML-KEM number-theoretic transforms and the strict test vectors.

The model follows Algorithms 9 and 10 of FIPS 203. tests/test_mlkem.py checks it against the definition of the
transform (remainders modulo X^2 - zeta^(2 BitRev7(i) + 1)), against polynomial multiplication, and against the
reference C code.

vectors(module, seed) returns the test vectors of one module. The fixed part is always the same; the random part
depends on the seed. Standard library only.
"""

import random

Q = 3329
N = 256
ZETA = 17
F = 3303  # 128^-1 mod q


def bitrev7(i):
    return int("{:07b}".format(i)[::-1], 2)


ZETAS = [pow(ZETA, bitrev7(i), Q) for i in range(128)]


def mod_mul(a, b):
    return a * b % Q


def butterfly(a, b, zeta, inverse):
    if inverse:
        return (a + b) % Q, zeta * (b - a) % Q
    t = zeta * b % Q
    return (a + t) % Q, (a - t) % Q


def ntt(f, layers=7):
    f, i, length = list(f), 1, 128
    for _ in range(layers):
        for start in range(0, N, 2 * length):
            zeta, i = ZETAS[i], i + 1
            for j in range(start, start + length):
                f[j], f[j + length] = butterfly(f[j], f[j + length], zeta, 0)
        length //= 2
    return f


def intt(f, layers=7, scale=True):
    f, i, length = list(f), 127, 2
    for _ in range(layers):
        for start in range(0, N, 2 * length):
            zeta, i = ZETAS[i], i - 1
            for j in range(start, start + length):
                f[j], f[j + length] = butterfly(f[j], f[j + length], zeta, 1)
        length *= 2
    return [x * F % Q for x in f] if scale else f


# ------------------------------------------------------------------ vectors
EDGE = (0, 1, 2, 1664, 1665, Q - 2, Q - 1)


def _mod_mul(rng):
    v = []

    def add(group, a, b):
        v.append(dict(group=group, note="", out={"r": mod_mul(a, b)}, **{"in": {"a": a, "b": b}}))

    for a in EDGE:
        for b in EDGE:
            add("edge", a, b)
    # Large products just above and just below a multiple of q. A quotient estimate that is off by one fails here.
    big = {}
    for a in range(Q - 1, 2600, -1):
        for r in (0, 1, 2, 3, Q - 3, Q - 2, Q - 1):
            b = r * pow(a, -1, Q) % Q
            if b > 2600:
                big.setdefault(r, []).append((a, b))
    for r in sorted(big):
        for a, b in sorted(big[r], key=lambda x: -x[0] * x[1])[:24]:
            add("near-multiple", a, b)
    for z in ZETAS + [F]:
        add("constants", rng.randrange(Q), z)
    for _ in range(200):
        add("random", rng.randrange(Q), rng.randrange(Q))
    return v


def _butterfly(rng):
    v = []

    def add(group, a, b, z, inv):
        x, y = butterfly(a, b, z, inv)
        t = "expected (b - a) mod q = %d" % ((b - a) % Q) if inv else "expected t = zeta * b mod q = %d" % (z * b % Q)
        v.append(
            dict(
                group=group,
                note=t,
                out={"out_a": x, "out_b": y},
                **{"in": {"a": a, "b": b, "zeta": z, "inverse": inv}},
            )
        )

    for inv in (0, 1):
        for a in EDGE:
            for b in EDGE:
                add("edge", a, b, rng.choice(ZETAS), inv)
        for z in ZETAS[1:]:
            # The sum and the difference just at q or 0: the final correction decides.
            for d in (-1, 0, 1):
                b = rng.randrange(Q)
                t = b if inv else z * b % Q
                add("carry", (rng.choice((t, Q - t)) + d) % Q, b, z, inv)
        for _ in range(100):
            add("random", rng.randrange(Q), rng.randrange(Q), rng.randrange(Q), inv)
    return v


def _transform(forward):
    def gen(rng):
        v = []

        def add(group, f, note):
            if forward:
                out, part = ntt(f), ntt(f, 1)
                name, pairs = "after the first layer (len = 128)", (0, 1, 128, 129)
            else:
                out, part = intt(f), intt(f, 1, False)
                name, pairs = "after the first layer (len = 2)", (0, 1, 2, 3)
            note += "; expected %s: %s" % (name, " ".join("f[%d]=%d" % (k, part[k]) for k in pairs))
            v.append(dict(group=group, note=note, out={}, mem={"f": (list(f), out)}, **{"in": {}}))

        add("constant", [0] * N, "all coefficients 0")
        add("constant", [1] * N, "all coefficients 1")
        add("constant", [Q - 1] * N, "all coefficients q-1")
        add("constant", [(Q - 1) * (k % 2) for k in range(N)], "0 and q-1 in turn")
        add("constant", [(Q - 1) * (k < 128) for k in range(N)], "q-1 in the lower half, 0 in the upper half")
        for k in (0, 1, 2, 3, 4, 63, 64, 127, 128, 129, 192, 253, 254, 255):
            for c in (1, Q - 1):
                add("single", [c * (j == k) for j in range(N)], "f[%d] = %d, all others 0" % (k, c))
        # The other transform of a simple polynomial: many equal or zero values inside.
        other = intt if forward else ntt
        for k in (0, 1, 2, 77, 255):
            add("structured", other([(Q - 1) * (j == k) for j in range(N)]), "transform of a single coefficient")
        add("structured", list(range(N)), "f[j] = j")
        add("structured", [Q - 1 - j for j in range(N)], "f[j] = q-1-j")
        for _ in range(4):
            add("small", [rng.choice((0, 1, 2, 3, Q - 3, Q - 2, Q - 1)) for _ in range(N)], "small coefficients")
        for _ in range(16):
            add("random", [rng.randrange(Q) for _ in range(N)], "random")
        return v

    return gen


GENERATORS = {"ModMul": _mod_mul, "Butterfly": _butterfly, "NTT": _transform(True), "INTT": _transform(False)}


def vectors(module, seed):
    rng = random.Random("%s-%d" % (module, seed))
    v = GENERATORS[module](rng)
    rng.shuffle(v)  # no fixed order, so that state kept between calls shows up
    return v
