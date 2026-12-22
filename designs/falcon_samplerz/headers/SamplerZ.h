#ifndef SAMPLERZ_H
#define SAMPLERZ_H
#include <ap_int.h>
#include <stdint.h>

int SamplerZ(double mu, double isigma, double sigma_min, ap_uint<72> BaseSampler_rand, uint8_t b_rand,
             uint8_t BerExp_rand0, uint8_t BerExp_rand1, int *result);

#endif // SAMPLERZ_H
