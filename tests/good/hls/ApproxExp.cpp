// Self-test design of the harness. Never shown to a model.
#include "ApproxExp.h"
#include <ap_int.h>

static uint64_t mul63(uint64_t a, uint64_t b) {
#pragma HLS INLINE
    ap_uint<128> p = (ap_uint<128>)a * (ap_uint<128>)b;
    return (uint64_t)(p >> 63);
}

uint64_t ApproxExp(double x, double ccs) {
    static const uint64_t C[13] = {
        0x00000004741183A3ULL, 0x00000036548CFC06ULL, 0x0000024FDCBF140AULL, 0x0000171D939DE045ULL,
        0x0000D00CF58F6F84ULL, 0x000680681CF796E3ULL, 0x002D82D8305B0FEAULL, 0x011111110E066FD0ULL,
        0x0555555555070F00ULL, 0x155555555581FF00ULL, 0x400000000002B400ULL, 0x7FFFFFFFFFFF4800ULL,
        0x8000000000000000ULL};
    const double TWO63 = 9223372036854775808.0;
    uint64_t z = (uint64_t)(x * TWO63);
    uint64_t c = (uint64_t)(ccs * TWO63);
    uint64_t y = C[0];
    for (int u = 1; u <= 12; u++) {
#pragma HLS PIPELINE off
        y = C[u] - mul63(z, y);
    }
    return mul63(c, y);
}
