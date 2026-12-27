`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_network.v -- runs the whole network on npu_top and dumps everything.
//
// Input, conv1, conv2, dense, output, in one simulation, using the shipped INT8
// weights and the shipped quantisation constants, with the eight digit images the
// generator chose. Nothing is compared in Verilog: the dump goes back to Python,
// which computes the same arithmetic independently and compares every layer. A
// testbench that checks itself against itself proves nothing.
//
// Files in, all hex, all written by hardware/rtl_network.py:
//   w.hex      weight store, conv1 block, conv2 block, two dense blocks
//   a.hex      the eight input images, 64 bytes each
//   pb.hex     per channel fixed point bias, 64 entries
//   ps.hex     per channel multiplier
//   psh.hex    per channel shift
//   prelu.hex  one flag per layer
//   pnosh.hex  one flag per layer: the classifier is not rounded
//   psat.hex   one clamp per layer
//
// Files out:
//   a_dump.txt activation store after the run: conv1 output and conv2 output
//   lo_dump.txt the ten logits per image, full fixed point width
//   stats.txt  cycles, tiles, zero operand count
// -----------------------------------------------------------------------------
module tb_network;
    localparam integer N = 8, W = 8, ACCW = 32, OW = 48, BIASW = 32, SCW = 20;
    localparam integer AMEM = 4096;

    reg clk = 0;
    reg rst_n = 0;
    always #5 clk = ~clk;

    reg                 w_load = 0;
    reg signed [W-1:0]  w_din = 0;
    reg [15:0]          w_addr = 0;
    reg                 a_load = 0;
    reg signed [W-1:0]  a_din = 0;
    reg [15:0]          a_addr = 0;
    reg                 p_load = 0;
    reg [5:0]           p_addr = 0;
    reg signed [BIASW-1:0] p_bias = 0;
    reg [SCW-1:0]       p_scale = 0;
    reg [5:0]           p_shift = 0;
    reg                 p_relu = 0, p_noshift = 0;
    reg signed [OW-1:0] p_sat = 0;
    reg                 run = 0;
    wire                busy, done;
    reg [5:0]           lo_addr = 0;
    wire signed [OW-1:0] lo_data;
    reg [11:0]          ba_addr = 0;
    wire signed [W-1:0] ba_data;
    wire [15:0]         ba_debug;
    wire [31:0]         cyc_total, zero_ops;
    wire [15:0]         tiles_done, tile_cycles;
    wire [95:0]         layer_cycles;
    wire [31:0]         requant_cycles;

    npu_top #(.N(N), .W(W), .ACCW(ACCW), .OW(OW), .BIASW(BIASW), .SCW(SCW),
              .AMEM(AMEM)) dut (
        .clk(clk), .rst_n(rst_n),
        .w_load(w_load), .w_din(w_din), .w_addr(w_addr),
        .a_load(a_load), .a_din(a_din), .a_addr(a_addr),
        .p_load(p_load), .p_addr(p_addr), .p_bias(p_bias), .p_scale(p_scale),
        .p_shift(p_shift), .p_relu(p_relu), .p_noshift(p_noshift), .p_sat(p_sat),
        .run(run), .busy(busy), .done(done),
        .lo_addr(lo_addr), .lo_data(lo_data),
        .ba_addr(ba_addr), .ba_data(ba_data), .ba_debug(ba_debug),
        .cyc_total(cyc_total), .tiles_done(tiles_done), .zero_ops(zero_ops),
        .tile_cycles(tile_cycles),
        .layer_cycles(layer_cycles), .requant_cycles(requant_cycles));

    reg signed [W-1:0]     wimg [0:4095];
    reg signed [W-1:0]     aimg [0:511];
    reg signed [BIASW-1:0] pb   [0:63];
    reg [SCW-1:0]          ps   [0:63];
    reg [5:0]              psh  [0:63];
    reg                    rlu  [0:2];
    reg                    nsh  [0:2];
    reg signed [OW-1:0]    sat  [0:2];

    integer i, f, guard;
    reg seen_done;

    initial begin
        $readmemh("w.hex", wimg);
        $readmemh("a.hex", aimg);
        $readmemh("pb.hex", pb);
        $readmemh("ps.hex", ps);
        $readmemh("psh.hex", psh);
        $readmemh("prelu.hex", rlu);
        $readmemh("pnosh.hex", nsh);
        $readmemh("psat.hex", sat);

        repeat (4) @(posedge clk);
        rst_n = 1;
        @(posedge clk);

        for (i = 0; i < 4096; i = i + 1) begin
            w_load = 1; w_addr = i[15:0]; w_din = wimg[i];
            @(posedge clk); #1;
        end
        w_load = 0;

        for (i = 0; i < 512; i = i + 1) begin
            a_load = 1; a_addr = i[15:0]; a_din = aimg[i];
            @(posedge clk); #1; #1;
        end
        a_load = 0;

        for (i = 0; i < 64; i = i + 1) begin
            p_load = 1; p_addr = i[5:0];
            p_bias = pb[i]; p_scale = ps[i]; p_shift = psh[i];
            p_relu = rlu[i/16]; p_noshift = nsh[i/16]; p_sat = sat[i/16];
            @(posedge clk); #1;
        end
        p_load = 0;
        @(posedge clk);

        run = 1;
        @(posedge clk); #1;
        run = 0;

        guard = 0;
        seen_done = 0;
        while (seen_done !== 1'b1 && guard < 1000000) begin
            @(posedge clk);
            if (done === 1'b1) seen_done = 1;
            guard = guard + 1;
        end
        repeat (4) @(posedge clk);

        // Read the memories hierarchically. A continuous assign from a memory
        // word into a wire is not reliably re-evaluated when the address changes,
        // which showed up as every second address reading as unknown.
        f = $fopen("a_dump.txt", "w");
        for (i = 0; i < 3840; i = i + 1)
            $fwrite(f, "%0d\n", $signed(dut.u_act.mem[i]));
        $fclose(f);

        f = $fopen("lo_dump.txt", "w");
        for (i = 0; i < 80; i = i + 1)
            $fwrite(f, "%0d\n", $signed(dut.logit[i]));
        $fclose(f);

        f = $fopen("stats.txt", "w");
        $fwrite(f, "cycles %0d\n", cyc_total);
        $fwrite(f, "tiles %0d\n", tiles_done);
        $fwrite(f, "zero_ops %0d\n", zero_ops);
        $fwrite(f, "layer0_cycles %0d\n", layer_cycles[31:0]);
        $fwrite(f, "layer1_cycles %0d\n", layer_cycles[63:32]);
        $fwrite(f, "layer2_cycles %0d\n", layer_cycles[95:64]);
        $fwrite(f, "requant_cycles %0d\n", requant_cycles);
        $fwrite(f, "done_seen %0d\n", seen_done);
        $fwrite(f, "guard %0d\n", guard);
        $fclose(f);

        $display("RESULT %s", (seen_done === 1'b1) ? "COMPLETED" : "TIMEOUT");
        $finish;
    end
endmodule
