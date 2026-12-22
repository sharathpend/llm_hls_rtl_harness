// Self-test design of the harness: a behavioral model for simulation only, not synthesizable.
// Never shown to a model.
module ApproxExp (
    input  wire        clk, rst_n, start,
    input  wire [63:0] x, ccs,
    output reg         done,
    output reg  [63:0] result
);
    function [63:0] to_fix63;           // floor(d * 2^63) for 0 <= d < 2
        input [63:0] d;
        integer sh;
        reg [52:0] m;
        begin
            m = {1'b1, d[51:0]};
            sh = $signed({1'b0, d[62:52]}) - 1012;
            if (d[62:52] == 0)  to_fix63 = 64'd0;
            else if (sh >= 0)   to_fix63 = m << sh;
            else if (sh > -64)  to_fix63 = m >> (-sh);
            else                to_fix63 = 64'd0;
        end
    endfunction

    function [63:0] approx;
        input [63:0] xd, cd;
        reg [63:0] C [0:12];
        reg [63:0] y, z;
        reg [127:0] p;
        integer u;
        begin
            C[0]  = 64'h00000004741183A3; C[1]  = 64'h00000036548CFC06; C[2]  = 64'h0000024FDCBF140A;
            C[3]  = 64'h0000171D939DE045; C[4]  = 64'h0000D00CF58F6F84; C[5]  = 64'h000680681CF796E3;
            C[6]  = 64'h002D82D8305B0FEA; C[7]  = 64'h011111110E066FD0; C[8]  = 64'h0555555555070F00;
            C[9]  = 64'h155555555581FF00; C[10] = 64'h400000000002B400; C[11] = 64'h7FFFFFFFFFFF4800;
            C[12] = 64'h8000000000000000;
            y = C[0]; z = to_fix63(xd);
            for (u = 1; u <= 12; u = u + 1) begin
                p = z * y;
                y = C[u] - p[126:63];
            end
            z = to_fix63(cd);
            p = z * y;
            approx = p[126:63];
        end
    endfunction

    reg        busy;
    reg [3:0]  cnt;
    reg [63:0] res_q;
    always @(posedge clk) begin
        if (!rst_n) begin
            busy <= 1'b0; done <= 1'b0; cnt <= 4'd0; result <= 64'd0;
        end else begin
            done <= 1'b0;
            if (start && !busy) begin
                busy <= 1'b1; cnt <= 4'd0; res_q <= approx(x, ccs);
            end else if (busy) begin
                cnt <= cnt + 4'd1;
                if (cnt == 4'd7) begin busy <= 1'b0; done <= 1'b1; result <= res_q; end
            end
        end
    end
endmodule
