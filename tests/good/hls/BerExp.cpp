// Self-test design of the harness. Never shown to a model.
#include "BerExp.h"
#include "ApproxExp.h"

int BerExp(uint8_t random_byte0, uint8_t random_byte1, double x, double ccs) {
    const double LN2 = 0.6931471805599453;
    const double INV_LN2 = 1.4426950408889634;
    int s = (int)(x * INV_LN2);
    double r = x - (double)s * LN2;
    int sh = (s > 63) ? 63 : s;
    uint64_t z = ((ApproxExp(r, ccs) << 1) - 1) >> sh;
    int z0 = (int)(z >> 56), z1 = (int)((z >> 48) & 0xFF);
    int d0 = (int)random_byte0 - z0, d1 = (int)random_byte1 - z1;
    return (d0 != 0) ? (d0 < 0) : (d1 < 0);
}
