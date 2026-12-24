/* Reference C code of the ML-KEM number-theoretic transforms, written after Algorithms 9 and 10 of FIPS 203.
 * Plain modular arithmetic: all inputs and outputs are in [0, Q-1]. */
#include <stdint.h>

#define N 256
#define Q 3329

/* zetas[i] = 17^BitRev7(i) mod Q */
static const uint16_t zetas[128] = {
       1, 1729, 2580, 3289, 2642,  630, 1897,  848, 1062, 1919,  193,  797, 2786, 3260,  569, 1746,
     296, 2447, 1339, 1476, 3046,   56, 2240, 1333, 1426, 2094,  535, 2882, 2393, 2879, 1974,  821,
     289,  331, 3253, 1756, 1197, 2304, 2277, 2055,  650, 1977, 2513,  632, 2865,   33, 1320, 1915,
    2319, 1435,  807,  452, 1438, 2868, 1534, 2402, 2647, 2617, 1481,  648, 2474, 3110, 1227,  910,
      17, 2761,  583, 2649, 1637,  723, 2288, 1100, 1409, 2662, 3281,  233,  756, 2156, 3015, 3050,
    1703, 1651, 2789, 1789, 1847,  952, 1461, 2687,  939, 2308, 2437, 2388,  733, 2337,  268,  641,
    1584, 2298, 2037, 3220,  375, 2549, 2090, 1645, 1063,  319, 2773,  757, 2099,  561, 2466, 2594,
    2804, 1092,  403, 1026, 1143, 2150, 2775,  886, 1722, 1212, 1874, 1029, 2110, 2935,  885, 2154
};

uint16_t ModMul(uint16_t a, uint16_t b) {
    return (uint16_t)(((uint32_t)a * b) % Q);
}

void Butterfly(uint16_t a, uint16_t b, uint16_t zeta, uint8_t inverse, uint16_t *out_a, uint16_t *out_b) {
    if (!inverse) {
        uint16_t t = ModMul(zeta, b);
        *out_a = (a + t) % Q;
        *out_b = (a + Q - t) % Q;
    } else {
        *out_a = (a + b) % Q;
        *out_b = ModMul(zeta, (b + Q - a) % Q);
    }
}

void NTT(uint16_t f[N]) {
    int i = 1;
    for (int len = 128; len >= 2; len /= 2)
        for (int start = 0; start < N; start += 2 * len) {
            uint16_t zeta = zetas[i++];
            for (int j = start; j < start + len; j++)
                Butterfly(f[j], f[j + len], zeta, 0, &f[j], &f[j + len]);
        }
}

void INTT(uint16_t f[N]) {
    int i = 127;
    for (int len = 2; len <= 128; len *= 2)
        for (int start = 0; start < N; start += 2 * len) {
            uint16_t zeta = zetas[i--];
            for (int j = start; j < start + len; j++)
                Butterfly(f[j], f[j + len], zeta, 1, &f[j], &f[j + len]);
        }
    for (int j = 0; j < N; j++)
        f[j] = ModMul(f[j], 3303);
}
