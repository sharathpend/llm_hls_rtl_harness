// Self-test design of the harness: a behavioral model for simulation only, not synthesizable.
// Never shown to a model.
module SamplerZ (
    input  wire               clk, rst_n, start,
    input  wire [63:0]        mu, isigma, sigma_min,
    input  wire [71:0]        BaseSampler_rand,
    input  wire [7:0]         b_rand, BerExp_rand0, BerExp_rand1,
    output reg                done, valid,
    output reg  signed [31:0] result
);
    real                rmu, r, isg, d, x;
    integer             fl, z, z0i;
    reg                 b_start;
    reg  [63:0]         x_q, ccs_q;
    wire                s_done, b_done, b_res;
    wire [4:0]          z0;

    BaseSampler u_base (.clk(clk), .rst_n(rst_n), .start(start), .random_bits(BaseSampler_rand), .done(s_done), .z0(z0));
    BerExp u_ber (.clk(clk), .rst_n(rst_n), .start(b_start), .random_byte0(BerExp_rand0), .random_byte1(BerExp_rand1),
                  .x(x_q), .ccs(ccs_q), .done(b_done), .result(b_res));

    always @(posedge clk) begin
        b_start <= 1'b0;
        done    <= 1'b0;
        if (rst_n && s_done) begin
            rmu = $bitstoreal(mu);
            isg = $bitstoreal(isigma);
            fl  = $rtoi(rmu);
            if (fl > rmu) fl = fl - 1;
            r   = rmu - fl;
            z0i = z0;
            z   = b_rand[0] ? 1 + z0i : -z0i;
            d   = z - r;
            x   = (d * d) * (isg * isg * 0.5) - (z0i * z0i) * 0.15086504887537272;
            x_q     <= $realtobits(x);
            ccs_q   <= $realtobits($bitstoreal(sigma_min) * isg);
            b_start <= 1'b1;
        end
        if (rst_n && b_done) begin
            done   <= 1'b1;
            valid  <= b_res;
            result <= z + fl;
        end
    end
endmodule
