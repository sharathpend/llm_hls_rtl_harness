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
