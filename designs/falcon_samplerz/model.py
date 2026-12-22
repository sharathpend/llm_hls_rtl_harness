"""Golden model of FALCON SamplerZ and its subroutines, and the strict test vectors.

The model follows Algorithms 12 to 15 of the FALCON specification v1.2 with 64-bit integers for
ApproxExp and IEEE 754 doubles (Python floats) for the rest. tests/test_model.py checks it against
Table 3.2 of the specification and against the Falcon reference C code.

vectors(module, seed) returns the test vectors of one module. The fixed part (known answers, table
boundaries, edge cases) is always the same; the random part depends on the seed.

Standard library only.
"""

import math
import os
import random
import struct
from decimal import Decimal, getcontext

getcontext().prec = 60
HERE = os.path.dirname(os.path.abspath(__file__))
M64 = (1 << 64) - 1

C = [
    0x00000004741183A3, 0x00000036548CFC06, 0x0000024FDCBF140A, 0x0000171D939DE045, 0x0000D00CF58F6F84,
    0x000680681CF796E3, 0x002D82D8305B0FEA, 0x011111110E066FD0, 0x0555555555070F00, 0x155555555581FF00,
    0x400000000002B400, 0x7FFFFFFFFFFF4800, 0x8000000000000000,
]  # fmt: skip
RCDT = [
    3024686241123004913666, 1564742784480091954050, 636254429462080897535, 199560484645026482916,
    47667343854657281903, 8595902006365044063, 1163297957344668388, 117656387352093658, 8867391802663976,
    496969357462633, 20680885154299, 638331848991, 14602316184, 247426747, 3104126, 28824, 198, 1,
]  # fmt: skip
LN2 = 0.6931471805599453
SIGMA_MIN = {512: 1.2778336969128337, 1024: 1.2982803343442921}
SIGMA_MAX = 1.8205
INV_2SQRSIGMA0 = 0.15086504887537272  # 1 / (2 * SIGMA_MAX^2)


def d2h(v):
    return struct.unpack(">Q", struct.pack(">d", v))[0]


def h2d(b):
    return struct.unpack(">d", struct.pack(">Q", b))[0]


# ------------------------------------------------------------------ algorithms
def base_sampler(u):
    return sum(u < t for t in RCDT)


def approx_exp(x, ccs):
    y, z = C[0], int(math.ldexp(x, 63))
    for u in range(1, 13):
        y = (C[u] - ((z * y) >> 63)) & M64
    return ((int(math.ldexp(ccs, 63)) * y) >> 63) & M64


def reduce_x(x):
    """s (not clamped) and r of BerExp."""
    s = int(x / LN2)
    return s, x - s * LN2


def ber_z(x, ccs):
    """The 64-bit threshold z of BerExp."""
    s, r = reduce_x(x)
    return ((2 * approx_exp(r, ccs) - 1) & M64) >> min(s, 63)


def compare(z, rand):
    """Bernoulli trial on the bytes of z, most significant first. All bytes equal: 0."""
    for k, b in enumerate(rand):
        t = (z >> (56 - 8 * k)) & 0xFF
        if b != t:
            return int(b < t)
    return 0


def ber_exp(b0, b1, x, ccs):
    return compare(ber_z(x, ccs), (b0, b1))


def trial(mu, isigma, sigma_min, u, b_rand):
    """One pass of the SamplerZ loop up to BerExp: z, x, ccs."""
    r = mu - math.floor(mu)
    z0, b = base_sampler(u), b_rand & 1
    z = b + (2 * b - 1) * z0
    x = (z - r) * (z - r) * (isigma * isigma * 0.5) - (z0 * z0) * INV_2SQRSIGMA0
    return z, x, sigma_min * isigma


def sampler_z(mu, isigma, sigma_min, u, b_rand, b0, b1):
    """One trial of SamplerZ. Returns (valid, result); result is None when the trial is rejected."""
    z, x, ccs = trial(mu, isigma, sigma_min, u, b_rand)
    if ber_exp(b0, b1, x, ccs):
        return 1, z + math.floor(mu)
    return 0, None


# --------------------------------------------------------------- vector helpers
def ideal_z(x, ccs):
    """2^64 * ccs * exp(-x) with 60 digits, to see how close the threshold is to a byte boundary."""
    return Decimal(2) ** 64 * Decimal(ccs) * (-Decimal(x)).exp()


def safe(x, ccs, slack=0.0, margin=2**34):
    """True if every accurate implementation has the same top 16 bits of z.

    A correct design may round differently from this model (ApproxExp within its tolerance, another
    order of the floating-point operations). Inputs whose z is within the margin of a change of the top
    16 bits, or whose x is almost a multiple of ln(2), have no single right answer and are not used.
    """
    if x < 1e-6 or abs(x / LN2 - round(x / LN2)) < 1e-7:
        return False
    if x / LN2 >= 63:
        return True
    top = ber_z(x, ccs) >> 48
    lo, hi = ideal_z(x * (1 + slack) + slack, ccs), ideal_z(max(x * (1 - slack) - slack, 0), ccs)
    return max(int(lo - margin), 0) >> 48 == top == int(hi + margin) >> 48


def around(z):
    """Random byte pairs around the threshold z. Together they fix the top 16 bits of z."""
    t0, t1 = z >> 56, (z >> 48) & 0xFF
    out = [(t0, t1, "equal")]
    if t1 > 0:
        out.append((t0, t1 - 1, "byte1-below"))
    if t1 < 255:
        out.append((t0, t1 + 1, "byte1-above"))
    if t0 > 0:
        out.append((t0 - 1, 255, "byte0-below"))
    if t0 < 255:
        out.append((t0 + 1, 0, "byte0-above"))
    return out


def near_target(rng, z):
    """A value close to z and only 2^27 to 2^33 away from a change of the top 16 bits of z. A result that is
    computed with too little precision lands on the wrong side; double precision is accurate enough."""
    return (((z >> 48) + rng.randrange(2)) << 48) + rng.choice((-1, 1)) * int(2 ** rng.uniform(27, 33))


def beside(z):
    """The two byte pairs that show on which side of the boundary z lies."""
    t = z >> 48
    return [(t >> 8, t & 0xFF, "near-equal")] + ([((t - 1) >> 8, (t - 1) & 0xFF, "near-below")] if t else [])


def kat(name):
    with open(os.path.join(HERE, "kat", name)) as f:
        rows = [l.strip().split(",") for l in f if l.strip() and l[0] != "#"]
    return [dict(zip(rows[0], r)) for r in rows[1:]]


def u_for(rng, z0):
    """A uniform 72-bit value for which BaseSampler returns z0."""
    hi = RCDT[z0 - 1] if z0 > 0 else 1 << 72
    lo = RCDT[z0] if z0 < 18 else 0
    return rng.randrange(lo, hi)


# --------------------------------------------------------------------- vectors
# A vector is a dict: "in" (input bits by name), "out" (expected output by name), "group", "note".
def _base_sampler(rng):
    v = [("known-answer", int(k["u"], 16)) for k in kat("basesampler.csv")]
    for i, t in enumerate(RCDT):  # below, at and above every table entry
        v += [("table-boundary", t - 1), ("table-boundary", t), ("table-boundary", t + 1)]
    v += [("edge", 0), ("edge", (1 << 72) - 1), ("edge", (1 << 64) - 1), ("edge", 1 << 64), ("edge", 1 << 71)]
    v += [("random", rng.getrandbits(72)) for _ in range(60)]
    v += [("random", u_for(rng, z)) for z in range(19) for _ in range(3)]
    return [dict(group=g, note="", out={"z0": base_sampler(u)}, **{"in": {"random_bits": u}}) for g, u in v]


def _approx_exp(rng):
    v = [("known-answer", h2d(int(k["x"], 16)), h2d(int(k["ccs"], 16))) for k in kat("approxexp.csv")]
    top = math.nextafter(LN2, 0) if hasattr(math, "nextafter") else h2d(d2h(LN2) - 1)
    lo, hi = SIGMA_MIN[512] / SIGMA_MAX, math.ldexp(2**53 - 1, -53)
    for ccs in (lo, 0.875, hi, 1.0):
        for x in (0.0, math.ldexp(1, -63), math.ldexp(1, -40), 1e-6, 0.25, 0.5, h2d(d2h(0.5) - 1), top):
            v.append(("edge", x, ccs))
    v += [("random", rng.uniform(0, LN2), rng.uniform(lo, 1)) for _ in range(80)]
    v += [
        ("random-small-x", math.ldexp(rng.uniform(1, 2), -rng.randrange(2, 55)), rng.uniform(lo, 1))
        for _ in range(30)
    ]
    return [
        dict(
            group=g,
            note="x=%.17g ccs=%.17g" % (x, c),
            out={"result": approx_exp(x, c)},
            **{"in": {"x": d2h(x), "ccs": d2h(c)}},
        )
        for g, x, c in v
    ]


def _ber(group, b0, b1, x, ccs, note=""):
    s, r = reduce_x(x)
    z = ber_z(x, ccs)
    info = "x=%.17g ccs=%.17g; expected s=%d r=%.17g ApproxExp(r,ccs)=0x%016x z[63:48]=0x%04x" % (
        x, ccs, min(s, 63), r, approx_exp(r, ccs), z >> 48,
    )  # fmt: skip
    return dict(
        group=group,
        note=(note + "; " if note else "") + info,
        out={"result": compare(z, (b0, b1))},
        **{"in": {"random_byte0": b0, "random_byte1": b1, "x": d2h(x), "ccs": d2h(ccs)}},
    )


def _ber_exp(rng):
    v = []
    for b in ((0xFE, 0xFF), (0xFF, 0xFE), (0xFF, 0xFF), (0, 0)):  # x = 0, ccs = 1: 2*y - 1 = 2^64 - 1
        v.append(_ber("edge", b[0], b[1], 0.0, 1.0))
    lo = SIGMA_MIN[512] / SIGMA_MAX

    def pick(s):
        for _ in range(10000):
            x, c = (s + rng.random()) * LN2, rng.uniform(lo, 1)
            if safe(x, c):
                return x, c
        raise ValueError("no usable input for s=%d" % s)

    for s in list(range(16)) + [0, 0, 0, 1, 1, 2, 2, 3]:  # z has at least one nonzero bit in its top 16
        x, c = pick(s)
        v += [_ber("threshold", b0, b1, x, c, t) for b0, b1, t in around(ber_z(x, c))]
    for k in range(24):  # z just beside a change of its top 16 bits: needs the full precision
        for _ in range(1000):
            x, c = (k % 8 + rng.random()) * LN2, rng.uniform(lo, 0.99)
            z = ber_z(x, c)
            c *= near_target(rng, z) / z  # z is proportional to ccs
            if lo < c < 1 and safe(x, c, 0, 2**24):
                break
        else:
            raise ValueError("no usable input")
        v += [_ber("near-boundary", b0, b1, x, c, t) for b0, b1, t in beside(ber_z(x, c))]
    for s in (16, 20, 31, 32, 33, 47, 48, 55, 62):
        x, c = pick(s)
        v += [_ber("large-s", 0, 0, x, c), _ber("large-s", 0, 1, x, c)]
    for s in (63, 64, 65, 72, 96, 127, 128, 129, 192, 256):  # clamp: result is always 0
        x, c = pick(s)
        v += [_ber("clamp", 0, 0, x, c), _ber("clamp", 0, 255, x, c)]
    for _ in range(60):
        x, c = min(rng.expovariate(1.0), 20.0), rng.uniform(lo, 1)
        if safe(x, c):
            v.append(_ber("random", rng.getrandbits(8), rng.getrandbits(8), x, c))
    return v


def _smp(group, mu, isigma, smin, u, b, b0, b1, note=""):
    z, x, ccs = trial(mu, isigma, smin, u, b)
    ok, res = sampler_z(mu, isigma, smin, u, b, b0, b1)
    info = "mu=%.17g; expected z0=%d z=%d x=%.17g ccs=%.17g z_BerExp[63:48]=0x%04x" % (
        mu, base_sampler(u), z, x, ccs, ber_z(x, ccs) >> 48,
    )  # fmt: skip
    names = ("mu", "isigma", "sigma_min", "BaseSampler_rand", "b_rand", "BerExp_rand0", "BerExp_rand1")
    vals = (d2h(mu), d2h(isigma), d2h(smin), u, b, b0, b1)
    out = {"valid": ok, "result": res}
    return dict(
        group=group, note=(note + "; " if note else "") + info, out=out, **{"in": dict(zip(names, vals))}
    )


def _sampler_z(rng):
    v = []
    for k in kat("samplerz.csv"):
        r = int(k["random"], 16)
        mu, isg = h2d(int(k["mu"], 16)), h2d(int(k["isigma"], 16))
        w = _smp(
            "known-answer",
            mu,
            isg,
            SIGMA_MIN[1024],
            r & ((1 << 72) - 1),
            r >> 72 & 0xFF,
            r >> 80,
            rng.getrandbits(8),
        )
        assert w["out"] == {"valid": 1, "result": int(k["z"])}, k
        v.append(w)

    def pick(z0, b, mu=None, close=False):
        for _ in range(10000):
            n = rng.choice((512, 1024))
            isg = 1.0 / rng.uniform(SIGMA_MIN[n] * 1.0001, SIGMA_MAX * 0.9999)
            m = mu if mu is not None else rng.uniform(-1000, 1000)
            u, br = u_for(rng, z0), rng.getrandbits(7) << 1 | b
            _, x, c = trial(m, isg, SIGMA_MIN[n], u, br)
            if close and x > 0:  # move mu until z is close to a boundary (Newton steps)
                t = near_target(rng, ber_z(x, c))
                for _ in range(8):
                    zi, x, c = trial(m, isg, SIGMA_MIN[n], u, br)
                    slope = ber_z(x, c) * (zi - (m - math.floor(m))) * isg * isg
                    m += (t - ber_z(x, c)) / slope if x > 0 and slope else 0
                _, x, c = trial(m, isg, SIGMA_MIN[n], u, br)
                if x <= 0 or abs(ber_z(x, c) - t) > 2**26 or not safe(x, c, 1e-13, 2**24):
                    continue
                return m, isg, SIGMA_MIN[n], u, br, ber_z(x, c)
            if safe(x, c, 1e-11):
                return m, isg, SIGMA_MIN[n], u, br, ber_z(x, c)
        raise ValueError("no usable input for z0=%d b=%d mu=%r" % (z0, b, mu))

    for z0 in (0, 0, 0, 1, 1, 1, 2, 2, 3, 4):
        for b in (0, 1):
            p = pick(z0, b)
            v += [_smp("threshold", *p[:5], b0, b1, t) for b0, b1, t in around(p[5])]
    for k in range(24):
        p = pick(k % 3, k >> 1 & 1, close=True)
        v += [_smp("near-boundary", *p[:5], b0, b1, t) for b0, b1, t in beside(p[5])]
    for z0 in range(5, 19):
        for b in (0, 1):
            v.append(_smp("large-z0", *pick(z0, b)[:5], 0, 0))
    # Integer mu (r = 0), mu just around an integer, results of -1 and 0, large mu of both signs.
    for mu in (
        0.5,
        -0.5,
        -0.25,
        -0.75,
        -1.5,
        3.0,
        -3.0,
        2.999999,
        -2.999999,
        8191.5,
        -8191.5,
        12288.25,
        -12289.75,
    ):
        for b in (0, 1):
            m, isg, smin, u, br, z = pick(1, b, mu)
            v += [_smp("mu-edge", m, isg, smin, u, br, b0, b1, t) for b0, b1, t in around(z)[:3]]
    for _ in range(80):
        z0 = base_sampler(rng.getrandbits(72))
        p = pick(z0, rng.getrandbits(1))
        v.append(_smp("random", *p[:5], rng.getrandbits(8), rng.getrandbits(8)))
    return v


GENERATORS = {
    "BaseSampler": _base_sampler,
    "ApproxExp": _approx_exp,
    "BerExp": _ber_exp,
    "SamplerZ": _sampler_z,
}


def vectors(module, seed):
    rng = random.Random("%s-%d" % (module, seed))
    v = GENERATORS[module](rng)
    rng.shuffle(v)  # no fixed order, so that state kept between calls shows up
    return v
