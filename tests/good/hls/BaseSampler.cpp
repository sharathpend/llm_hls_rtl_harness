// Self-test design of the harness. Never shown to a model.
#include "BaseSampler.h"

int BaseSampler(ap_uint<72> random_bits) {
    static const ap_uint<72> RCDT[18] = {
        ap_uint<72>("3024686241123004913666"), ap_uint<72>("1564742784480091954050"),
        ap_uint<72>("636254429462080897535"), ap_uint<72>("199560484645026482916"),
        ap_uint<72>("47667343854657281903"), ap_uint<72>("8595902006365044063"),
        ap_uint<72>("1163297957344668388"), ap_uint<72>("117656387352093658"),
        ap_uint<72>("8867391802663976"), ap_uint<72>("496969357462633"),
        ap_uint<72>("20680885154299"), ap_uint<72>("638331848991"),
        ap_uint<72>("14602316184"), ap_uint<72>("247426747"),
        ap_uint<72>("3104126"), ap_uint<72>("28824"),
        ap_uint<72>("198"), ap_uint<72>("1")};
#pragma HLS ARRAY_PARTITION variable=RCDT complete
    ap_uint<5> z0 = 0;
    for (int i = 0; i < 18; i++) {
#pragma HLS UNROLL
        z0 += (random_bits < RCDT[i]) ? 1 : 0;
    }
    return (int)z0;
}
