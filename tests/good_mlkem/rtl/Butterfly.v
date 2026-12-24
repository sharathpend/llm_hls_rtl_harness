// One butterfly. The inputs are stable until done.
module Butterfly (
    input  wire        clk, rst_n, start,
    input  wire [11:0] a, b, zeta,
    input  wire        inverse,
    output reg         done,
    output reg  [11:0] out_a, out_b
);
    function [11:0] add(input [11:0] x, input [11:0] y);
        reg [12:0] s;
        begin s = x + y; add = (s >= 13'd3329) ? s - 13'd3329 : s; end
    endfunction
    function [11:0] sub(input [11:0] x, input [11:0] y);
        reg [12:0] s;
        begin s = {1'b0, x} - {1'b0, y}; sub = s[12] ? s + 13'd3329 : s; end
    endfunction
    reg         m_start;
    reg  [11:0] m_b;
    wire        m_done;
    wire [11:0] m_r;
    ModMul u_mul (.clk(clk), .rst_n(rst_n), .start(m_start), .a(zeta), .b(m_b), .done(m_done), .r(m_r));
    always @(posedge clk) begin
        m_b <= inverse ? sub(b, a) : b;
        if (!rst_n) begin
            m_start <= 1'b0; done <= 1'b0;
        end else begin
            m_start <= start; done <= m_done;
        end
        if (m_done) begin
            out_a <= inverse ? add(a, b) : add(a, m_r);
            out_b <= inverse ? m_r : sub(a, m_r);
        end
    end
endmodule
