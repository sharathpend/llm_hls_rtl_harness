// Self-test design of the harness. Never shown to a model.
module BaseSampler (
    input  wire        clk, rst_n, start,
    input  wire [71:0] random_bits,
    output reg         done,
    output reg  [4:0]  z0
);
    wire [17:0] lt;
    assign lt[0]  = random_bits < 72'd3024686241123004913666;
    assign lt[1]  = random_bits < 72'd1564742784480091954050;
    assign lt[2]  = random_bits < 72'd636254429462080897535;
    assign lt[3]  = random_bits < 72'd199560484645026482916;
    assign lt[4]  = random_bits < 72'd47667343854657281903;
    assign lt[5]  = random_bits < 72'd8595902006365044063;
    assign lt[6]  = random_bits < 72'd1163297957344668388;
    assign lt[7]  = random_bits < 72'd117656387352093658;
    assign lt[8]  = random_bits < 72'd8867391802663976;
    assign lt[9]  = random_bits < 72'd496969357462633;
    assign lt[10] = random_bits < 72'd20680885154299;
    assign lt[11] = random_bits < 72'd638331848991;
    assign lt[12] = random_bits < 72'd14602316184;
    assign lt[13] = random_bits < 72'd247426747;
    assign lt[14] = random_bits < 72'd3104126;
    assign lt[15] = random_bits < 72'd28824;
    assign lt[16] = random_bits < 72'd198;
    assign lt[17] = random_bits < 72'd1;

    reg [4:0] sum;
    integer   i;
    always @* begin
        sum = 5'd0;
        for (i = 0; i < 18; i = i + 1) sum = sum + {4'd0, lt[i]};
    end

    always @(posedge clk) begin
        done <= rst_n && start;
        if (start) z0 <= sum;
    end
endmodule
