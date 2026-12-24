#include "ModMul.h"

uint16_t ModMul(uint16_t a, uint16_t b) {
#pragma HLS PIPELINE II=1
    uint32_t p = (uint32_t)a * b;
    uint32_t t = (uint32_t)(((uint64_t)p * 5039) >> 24);
    uint32_t r = p - t * 3329;
    return r >= 3329 ? r - 3329 : r;
}
