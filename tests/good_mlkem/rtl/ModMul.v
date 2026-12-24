// a * b mod 3329 with Barrett reduction, 3 stages, a new start in every cycle is possible.
module ModMul (
    input  wire        clk, rst_n, start,
    input  wire [11:0] a, b,
    output wire        done,
    output reg  [11:0] r
);
    reg  [2:0]  v;
    reg  [23:0] p1, p2;
    reg  [12:0] t2;
    wire [36:0] e = p1 * 13'd5039;
    wire [24:0] d = p2 - t2 * 12'd3329;
    assign done = v[2];
    always @(posedge clk) begin
        v  <= rst_n ? {v[1:0], start} : 3'b000;
        p1 <= a * b;
        p2 <= p1;
        t2 <= e[36:24];
        r  <= (d >= 25'd3329) ? d - 25'd3329 : d;
    end
endmodule
