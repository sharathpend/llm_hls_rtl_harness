#include "Butterfly.h"
#include "ModMul.h"
#define Q 3329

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
