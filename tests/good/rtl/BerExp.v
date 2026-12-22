// Self-test design of the harness: a behavioral model for simulation only, not synthesizable.
// Never shown to a model.
module BerExp (
    input  wire        clk, rst_n, start,
    input  wire [7:0]  random_byte0, random_byte1,
    input  wire [63:0] x, ccs,
    output reg         done,
    output reg  [0:0]  result
);
    localparam real LN2 = 0.69314718055994530941723212145818;
    real    xr, rr;
    integer s_i;
    reg  [5:0]  s_q;
    reg  [7:0]  rb_q, rb1_q;
    reg  [63:0] r_q, ccs_q, z;
    reg         a_start, busy;
    wire        a_done;
    wire [63:0] a_res;

    ApproxExp u_approx (.clk(clk), .rst_n(rst_n), .start(a_start), .x(r_q), .ccs(ccs_q),
                        .done(a_done), .result(a_res));

    always @(posedge clk) begin
        if (!rst_n) begin
            busy <= 1'b0; a_start <= 1'b0; done <= 1'b0; result <= 1'b0;
        end else begin
            a_start <= 1'b0; done <= 1'b0;
            if (start && !busy) begin
                xr  = $bitstoreal(x);
                s_i = $rtoi(xr / LN2);
                rr  = xr - s_i * LN2;
                if (s_i > 63) s_i = 63;
                s_q <= s_i; r_q <= $realtobits(rr); ccs_q <= ccs; rb_q <= random_byte0; rb1_q <= random_byte1;
                busy <= 1'b1; a_start <= 1'b1;
            end else if (busy && a_done) begin
                z = ((a_res << 1) - 64'd1) >> s_q;
                result <= (rb_q != z[63:56]) ? (rb_q < z[63:56]) : (rb1_q < z[55:48]);
                done <= 1'b1; busy <= 1'b0;
            end
        end
    end
endmodule
