// Self-test design of the harness. Never shown to a model.
#include "SamplerZ.h"
#include "BaseSampler.h"
#include "BerExp.h"

int SamplerZ(double mu, double isigma, double sigma_min, ap_uint<72> BaseSampler_rand, uint8_t b_rand,
             uint8_t BerExp_rand0, uint8_t BerExp_rand1, int *result) {
    const double INV_2SQRSIGMA0 = 0.15086504887537272; // 1 / (2 * 1.8205^2)
    int fl = (int)mu;
    if ((double)fl > mu) fl--;
    double r = mu - (double)fl;
    double ccs = sigma_min * isigma;
    int z0 = BaseSampler(BaseSampler_rand);
    int b = b_rand & 1;
    int z = b + (2 * b - 1) * z0;
    double d = (double)z - r;
    double x = (d * d) * (isigma * isigma * 0.5) - (double)(z0 * z0) * INV_2SQRSIGMA0;
    int ok = BerExp(BerExp_rand0, BerExp_rand1, x, ccs);
    *result = z + fl;
    return ok;
}
