`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// probe_n2.v -- the cheapest submission candidate, as a block with pins.
//
// A boundary-law probe at N = 2, sixteen-bit readout bus, eight taps a frame, on a
// clock. It is deliberately the small configuration: measured at 31,079 um2 of
// mapped logic, about four shared-shuttle tiles, and small enough to place and route on
// the machine this repository is developed on -- which is the whole point of having a
// last stage that costs nothing.
//
// The wrapper exists so the block has ports. A top-level module with an empty port list
// cannot be placed or routed (there is nothing to connect), and the first attempt to
// route the probe failed for exactly that reason.
// -----------------------------------------------------------------------------
module probe_n2 (
    input  wire       clk_i,
    input  wire       rst_n_i,
    input  wire [7:0] cmd,
    input  wire       cmd_stb,
    output wire [7:0] resp,
    output wire       resp_stb,
    output wire       busy_o,
    output wire       done_o,
    output wire       clk_mon
);
    bl_probe_ctrl #(
        .N(2), .W(8), .ACCW(32), .MB(16), .KLEN(8),
        // the CRC-8 of the frame this configuration must capture, taken from the closed-form
        // golden matrix in the testbench, not from this design's own output -- a known answer that
        // was copied from the design would agree with a broken design
        .CRC_GOLD(8'h39)
    ) dut (
        .clk_i(clk_i), .rst_n_i(rst_n_i), .cmd(cmd), .cmd_stb(cmd_stb),
        .resp(resp), .resp_stb(resp_stb), .busy_o(busy_o), .done_o(done_o),
        .clk_mon(clk_mon)
    );
endmodule
