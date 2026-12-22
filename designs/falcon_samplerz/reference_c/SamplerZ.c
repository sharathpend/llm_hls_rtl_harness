/*
 * Excerpts of the Falcon reference implementation (fpr.h, sign.c).
 *
 * ==========================(LICENSE BEGIN)============================
 *
 * Copyright (c) 2017-2019  Falcon Project
 *
 * Permission is hereby granted, free of charge, to any person obtaining
 * a copy of this software and associated documentation files (the
 * "Software"), to deal in the Software without restriction, including
 * without limitation the rights to use, copy, modify, merge, publish,
 * distribute, sublicense, and/or sell copies of the Software, and to
 * permit persons to whom the Software is furnished to do so, subject to
 * the following conditions:
 *
 * The above copyright notice and this permission notice shall be
 * included in all copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
 * EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
 * MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
 * IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
 * CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
 * TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
 * SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
 *
 * ===========================(LICENSE END)=============================
 *
 * @author   Thomas Pornin <thomas.pornin@nccgroup.com>
 */

/*
 * Source: Falcon reference implementation, https://falcon-sign.info/impl/falcon.h.html
 * (files fpr.h and sign.c), retrieved 2026-12-20.
 *
 * Stripped to the parts that run for the sampler:
 *  - native floating-point build (FALCON_FPNATIVE): fpr is a wrapped double;
 *  - portable code path only: the FALCON_AVX2 branches are removed;
 *  - only the functions and constants that the sampler uses are kept.
 * The code and comments are otherwise unchanged. The random bytes come from
 * the PRNG calls prng_get_u8() and prng_get_u64(), which are not included.
 */

#include <stdint.h>
#include <stddef.h>

typedef struct prng { int opaque; } prng;  /* PRNG state, not included (placeholder) */
uint64_t prng_get_u64(prng *p);  /* next 8 PRNG bytes, little-endian */
unsigned prng_get_u8(prng *p);   /* next PRNG byte */

/*
 * We wrap the native 'double' type into a structure so that the C compiler
 * complains if we inadvertently use raw arithmetic operators on the 'fpr'
 * type instead of using the inline functions below. This should have no
 * extra runtime cost, since all the functions below are 'inline'.
 */
typedef struct { double v; } fpr;

static inline fpr
FPR(double v)
{
        fpr x;

        x.v = v;
        return x;
}

static inline fpr
fpr_of(int64_t i)
{
        return FPR((double)i);
}

static const fpr fpr_inv_2sqrsigma0 = { .150865048875372721532312163019 };
static const fpr fpr_log2 = { 0.69314718055994530941723212146 };
static const fpr fpr_inv_log2 = { 1.4426950408889634073599246810 };
static const fpr fpr_ptwo63 = { 9223372036854775808.0 };

static inline int64_t
fpr_floor(fpr x)
{
        int64_t r;

        /*
         * The cast performs a trunc() (rounding toward 0) and thus is
         * wrong by 1 for most negative values. The correction below is
         * constant-time as long as the compiler turns the
         * floating-point conversion result into a 0/1 integer without a
         * conditional branch or another non-constant-time construction.
         * This should hold on all modern architectures with an FPU (and
         * if it is false on a given arch, then chances are that the FPU
         * itself is not constant-time, making the point moot).
         */
        r = (int64_t)x.v;
        return r - (x.v < (double)r);
}

static inline int64_t
fpr_trunc(fpr x)
{
        return (int64_t)x.v;
}

static inline fpr
fpr_sub(fpr x, fpr y)
{
        return FPR(x.v - y.v);
}

static inline fpr
fpr_half(fpr x)
{
        return FPR(x.v * 0.5);
}

static inline fpr
fpr_mul(fpr x, fpr y)
{
        return FPR(x.v * y.v);
}

static inline fpr
fpr_sqr(fpr x)
{
        return FPR(x.v * x.v);
}

static inline uint64_t
fpr_expm_p63(fpr x, fpr ccs)
{
        /*
         * Polynomial approximation of exp(-x) is taken from FACCT:
         *   https://eprint.iacr.org/2018/1234
         * Specifically, values are extracted from the implementation
         * referenced from the FACCT article, and available at:
         *   https://github.com/raykzhao/gaussian
         * Tests over more than 24 billions of random inputs in the
         * 0..log(2) range have never shown a deviation larger than
         * 2^(-50) from the true mathematical value.
         */


        /*
         * Normal implementation uses Horner's method, which minimizes
         * the number of operations.
         */

        double d, y;

        d = x.v;
        y = 0.000000002073772366009083061987;
        y = 0.000000025299506379442070029551 - y * d;
        y = 0.000000275607356160477811864927 - y * d;
        y = 0.000002755586350219122514855659 - y * d;
        y = 0.000024801566833585381209939524 - y * d;
        y = 0.000198412739277311890541063977 - y * d;
        y = 0.001388888894063186997887560103 - y * d;
        y = 0.008333333327800835146903501993 - y * d;
        y = 0.041666666666110491190622155955 - y * d;
        y = 0.166666666666984014666397229121 - y * d;
        y = 0.500000000000019206858326015208 - y * d;
        y = 0.999999999999994892974086724280 - y * d;
        y = 1.000000000000000000000000000000 - y * d;
        y *= ccs.v;
        return (uint64_t)(y * fpr_ptwo63.v);

}

/*
 * Sample an integer value along a half-gaussian distribution centered
 * on zero and standard deviation 1.8205, with a precision of 72 bits.
 */
int
gaussian0_sampler(prng *p)
{

        static const uint32_t dist[] = {
                10745844u,  3068844u,  3741698u,
                 5559083u,  1580863u,  8248194u,
                 2260429u, 13669192u,  2736639u,
                  708981u,  4421575u, 10046180u,
                  169348u,  7122675u,  4136815u,
                   30538u, 13063405u,  7650655u,
                    4132u, 14505003u,  7826148u,
                     417u, 16768101u, 11363290u,
                      31u,  8444042u,  8086568u,
                       1u, 12844466u,   265321u,
                       0u,  1232676u, 13644283u,
                       0u,    38047u,  9111839u,
                       0u,      870u,  6138264u,
                       0u,       14u, 12545723u,
                       0u,        0u,  3104126u,
                       0u,        0u,    28824u,
                       0u,        0u,      198u,
                       0u,        0u,        1u
        };

        uint32_t v0, v1, v2, hi;
        uint64_t lo;
        size_t u;
        int z;

        /*
         * Get a random 72-bit value, into three 24-bit limbs v0..v2.
         */
        lo = prng_get_u64(p);
        hi = prng_get_u8(p);
        v0 = (uint32_t)lo & 0xFFFFFF;
        v1 = (uint32_t)(lo >> 24) & 0xFFFFFF;
        v2 = (uint32_t)(lo >> 48) | (hi << 16);

        /*
         * Sampled value is z, such that v0..v2 is lower than the first
         * z elements of the table.
         */
        z = 0;
        for (u = 0; u < (sizeof dist) / sizeof(dist[0]); u += 3) {
                uint32_t w0, w1, w2, cc;

                w0 = dist[u + 2];
                w1 = dist[u + 1];
                w2 = dist[u + 0];
                cc = (v0 - w0) >> 31;
                cc = (v1 - w1 - cc) >> 31;
                cc = (v2 - w2 - cc) >> 31;
                z += (int)cc;
        }
        return z;

}

/*
 * Sample a bit with probability exp(-x) for some x >= 0.
 */
static int
BerExp(prng *p, fpr x, fpr ccs)
{
        int s, i;
        fpr r;
        uint32_t sw, w;
        uint64_t z;

        /*
         * Reduce x modulo log(2): x = s*log(2) + r, with s an integer,
         * and 0 <= r < log(2). Since x >= 0, we can use fpr_trunc().
         */
        s = (int)fpr_trunc(fpr_mul(x, fpr_inv_log2));
        r = fpr_sub(x, fpr_mul(fpr_of(s), fpr_log2));

        /*
         * It may happen (quite rarely) that s >= 64; if sigma = 1.2
         * (the minimum value for sigma), r = 0 and b = 1, then we get
         * s >= 64 if the half-Gaussian produced a z >= 13, which happens
         * with probability about 0.000000000230383991, which is
         * approximatively equal to 2^(-32). In any case, if s >= 64,
         * then BerExp will be non-zero with probability less than
         * 2^(-64), so we can simply saturate s at 63.
         */
        sw = (uint32_t)s;
        sw ^= (sw ^ 63) & -((63 - sw) >> 31);
        s = (int)sw;

        /*
         * Compute exp(-r); we know that 0 <= r < log(2) at this point, so
         * we can use fpr_expm_p63(), which yields a result scaled to 2^63.
         * We scale it up to 2^64, then right-shift it by s bits because
         * we really want exp(-x) = 2^(-s)*exp(-r).
         *
         * The "-1" operation makes sure that the value fits on 64 bits
         * (i.e. if r = 0, we may get 2^64, and we prefer 2^64-1 in that
         * case). The bias is negligible since fpr_expm_p63() only computes
         * with 51 bits of precision or so.
         */
        z = ((fpr_expm_p63(r, ccs) << 1) - 1) >> s;

        /*
         * Sample a bit with probability exp(-x). Since x = s*log(2) + r,
         * exp(-x) = 2^-s * exp(-r), we compare lazily exp(-x) with the
         * PRNG output to limit its consumption, the sign of the difference
         * yields the expected result.
         */
        i = 64;
        do {
                i -= 8;
                w = prng_get_u8(p) - ((uint32_t)(z >> i) & 0xFF);
        } while (!w && i > 0);
        return (int)(w >> 31);
}

/* Sampler context (from inner.h): PRNG state and sigma_min. */
typedef struct {
        prng p;
        fpr sigma_min;
} sampler_context;

/*
 * The sampler produces a random integer that follows a discrete Gaussian
 * distribution, centered on mu, and with standard deviation sigma. The
 * provided parameter isigma is equal to 1/sigma.
 *
 * The value of sigma MUST lie between 1 and 2 (i.e. isigma lies between
 * 0.5 and 1); in Falcon, sigma should always be between 1.2 and 1.9.
 */
int
sampler(void *ctx, fpr mu, fpr isigma)
{
        sampler_context *spc;
        int s;
        fpr r, dss, ccs;

        spc = ctx;

        /*
         * Center is mu. We compute mu = s + r where s is an integer
         * and 0 <= r < 1.
         */
        s = (int)fpr_floor(mu);
        r = fpr_sub(mu, fpr_of(s));

        /*
         * dss = 1/(2*sigma^2) = 0.5*(isigma^2).
         */
        dss = fpr_half(fpr_sqr(isigma));

        /*
         * ccs = sigma_min / sigma = sigma_min * isigma.
         */
        ccs = fpr_mul(isigma, spc->sigma_min);

        /*
         * We now need to sample on center r.
         */
        for (;;) {
                int z0, z, b;
                fpr x;

                /*
                 * Sample z for a Gaussian distribution. Then get a
                 * random bit b to turn the sampling into a bimodal
                 * distribution: if b = 1, we use z+1, otherwise we
                 * use -z. We thus have two situations:
                 *
                 *  - b = 1: z >= 1 and sampled against a Gaussian
                 *    centered on 1.
                 *  - b = 0: z <= 0 and sampled against a Gaussian
                 *    centered on 0.
                 */
                z0 = gaussian0_sampler(&spc->p);
                b = (int)prng_get_u8(&spc->p) & 1;
                z = b + ((b << 1) - 1) * z0;

                /*
                 * Rejection sampling. We want a Gaussian centered on r;
                 * but we sampled against a Gaussian centered on b (0 or
                 * 1). But we know that z is always in the range where
                 * our sampling distribution is greater than the Gaussian
                 * distribution, so rejection works.
                 *
                 * We got z with distribution:
                 *    G(z) = exp(-((z-b)^2)/(2*sigma0^2))
                 * We target distribution:
                 *    S(z) = exp(-((z-r)^2)/(2*sigma^2))
                 * Rejection sampling works by keeping the value z with
                 * probability S(z)/G(z), and starting again otherwise.
                 * This requires S(z) <= G(z), which is the case here.
                 * Thus, we simply need to keep our z with probability:
                 *    P = exp(-x)
                 * where:
                 *    x = ((z-r)^2)/(2*sigma^2) - ((z-b)^2)/(2*sigma0^2)
                 *
                 * Here, we scale up the Bernouilli distribution, which
                 * makes rejection more probable, but makes rejection
                 * rate sufficiently decorrelated from the Gaussian
                 * center and standard deviation that the whole sampler
                 * can be said to be constant-time.
                 */
                x = fpr_mul(fpr_sqr(fpr_sub(fpr_of(z), r)), dss);
                x = fpr_sub(x, fpr_mul(fpr_of(z0 * z0), fpr_inv_2sqrsigma0));
                if (BerExp(&spc->p, x, ccs)) {
                        /*
                         * Rejection sampling was centered on r, but the
                         * actual center is mu = s + r.
                         */
                        return s + z;
                }
        }
}
