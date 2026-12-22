// Simulation models of the five floating-point IP cores, for the quick backend (Icarus Verilog) only.
// They follow the settings of the .xci files: double precision, 5 cycles, blocking flow control, no
// result tready, no reset. The Vivado backend uses AMD's own models, and its result is the one that counts.
//
// Simplifications: an operand waits in a one-entry buffer until its partner arrives (the real core has a
// deeper buffer), and denormal numbers are not flushed to zero.
`timescale 1ns/1ps

module fp_ip_pipe #(parameter OP = 0) (
    input  wire        aclk,
    input  wire        a_tvalid, output wire a_tready, input wire [63:0] a_tdata,
    input  wire        b_tvalid, output wire b_tready, input wire [63:0] b_tdata,
    output wire        r_tvalid, output wire [63:0] r_tdata
);
    localparam ADD = 0, SUB = 1, MUL = 2, FP2I = 3, I2FP = 4;
    localparam UNARY = (OP == FP2I) || (OP == I2FP);

    reg         ha = 1'b0, hb = 1'b0;   // operand buffers
    reg  [63:0] qa, qb;
    reg  [4:0]  v = 5'b0;
    reg  [63:0] d [0:4];
    integer     k;

    assign a_tready = !ha;
    assign b_tready = !hb;
    wire        va = ha || (a_tvalid === 1'b1);
    wire        vb = UNARY || hb || (b_tvalid === 1'b1);
    wire        go = va && vb;
    wire [63:0] a  = ha ? qa : a_tdata;
    wire [63:0] b  = hb ? qb : b_tdata;

    // Round to nearest, ties to even; saturate to the 64-bit signed range.
    function [63:0] to_int(input [63:0] f);
        reg [10:0] e; reg [117:0] m; reg [63:0] i; reg half, sticky;
        begin
            e = f[62:52];
            m = {64'd0, 1'b1, f[51:0], 1'b0};               // value = m * 2^(e - 1023 - 53)
            if (e < 1022) to_int = 64'd0;
            else if (e >= 1086) to_int = f[63] ? 64'h8000000000000000 : 64'h7FFFFFFFFFFFFFFF;
            else begin
                m = m << (e - 1022);                          // 54 fraction bits
                i = m[117:54]; half = m[53]; sticky = |m[52:0];
                if (half && (sticky || i[0])) i = i + 64'd1;
                to_int = f[63] ? -i : i;
            end
        end
    endfunction

    // Exact conversion with round to nearest even (a direct $itor would only take 32 bits).
    function [63:0] to_fp(input [63:0] x);
        reg s; reg [63:0] m; reg [10:0] e; reg [53:0] r; integer n;
        begin
            s = x[63]; m = s ? -x : x;
            if (m == 0) to_fp = 64'd0;
            else begin
                n = 0;
                while (!m[63]) begin m = m << 1; n = n + 1; end
                e = 1023 + 63 - n;
                r = {1'b0, m[63:11]};
                if (m[10] && (|m[9:0] || m[11])) r = r + 54'd1;
                if (r[53]) begin r = r >> 1; e = e + 11'd1; end
                to_fp = {s, e, r[51:0]};
            end
        end
    endfunction

    always @(posedge aclk) begin
        if (go) begin
            ha <= 1'b0; hb <= 1'b0;
            // A partner that arrives while the other operand leaves the buffer is used in this same step.
        end else begin
            if (a_tvalid === 1'b1 && !ha) begin ha <= 1'b1; qa <= a_tdata; end
            if (!UNARY && b_tvalid === 1'b1 && !hb) begin hb <= 1'b1; qb <= b_tdata; end
        end
        v <= {v[3:0], go};
        for (k = 4; k > 0; k = k - 1) d[k] <= d[k-1];
        case (OP)
            ADD:     d[0] <= $realtobits($bitstoreal(a) + $bitstoreal(b));
            SUB:     d[0] <= $realtobits($bitstoreal(a) - $bitstoreal(b));
            MUL:     d[0] <= $realtobits($bitstoreal(a) * $bitstoreal(b));
            FP2I:    d[0] <= (^a === 1'bx) ? 64'bx : to_int(a);
            default: d[0] <= (^a === 1'bx) ? 64'bx : to_fp(a);
        endcase
    end
    assign r_tvalid = v[4];
    assign r_tdata  = d[4];
endmodule

`define FP_IP_BINARY(NAME, CODE) \
module NAME ( \
    input wire aclk, \
    input wire s_axis_a_tvalid, output wire s_axis_a_tready, input wire [63:0] s_axis_a_tdata, \
    input wire s_axis_b_tvalid, output wire s_axis_b_tready, input wire [63:0] s_axis_b_tdata, \
    output wire m_axis_result_tvalid, output wire [63:0] m_axis_result_tdata); \
    fp_ip_pipe #(.OP(CODE)) p (.aclk(aclk), \
        .a_tvalid(s_axis_a_tvalid), .a_tready(s_axis_a_tready), .a_tdata(s_axis_a_tdata), \
        .b_tvalid(s_axis_b_tvalid), .b_tready(s_axis_b_tready), .b_tdata(s_axis_b_tdata), \
        .r_tvalid(m_axis_result_tvalid), .r_tdata(m_axis_result_tdata)); \
endmodule

`define FP_IP_UNARY(NAME, CODE) \
module NAME ( \
    input wire aclk, \
    input wire s_axis_a_tvalid, output wire s_axis_a_tready, input wire [63:0] s_axis_a_tdata, \
    output wire m_axis_result_tvalid, output wire [63:0] m_axis_result_tdata); \
    fp_ip_pipe #(.OP(CODE)) p (.aclk(aclk), \
        .a_tvalid(s_axis_a_tvalid), .a_tready(s_axis_a_tready), .a_tdata(s_axis_a_tdata), \
        .b_tvalid(1'b0), .b_tready(), .b_tdata(64'd0), \
        .r_tvalid(m_axis_result_tvalid), .r_tdata(m_axis_result_tdata)); \
endmodule

`FP_IP_BINARY(floating_point_add, 0)
`FP_IP_BINARY(floating_point_subtract, 1)
`FP_IP_BINARY(floating_point_multiply, 2)
`FP_IP_UNARY(floating_point_fp2i, 3)
`FP_IP_UNARY(floating_point_i2fp, 4)
