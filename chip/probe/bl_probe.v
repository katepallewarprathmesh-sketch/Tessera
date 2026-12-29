`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// bl_probe.v -- the boundary-law probe: one frame of the mesh, and a readout
// bus whose width is a parameter.
//
// This file exists for one experiment, and it is the only reason to build
// silicon out of this repository.
//
// The law (reports/genesis/generation10.json, docs/GENESIS.md 11.7) says a tile
// has to be worth at least 2*N^3 MACs before the operand port can feed it, and
// that the array's usable rate is set by whichever of three things runs out
// first: the operand stream, the mesh, or the readout bus. The first two are
// arithmetic we can already count exactly. The third is a wire with
// capacitance on it, and no simulator will tell you what it costs.
//
// So the probe streams a known frame through the *unmodified* systolic_array,
// captures C when the wavefront retires, and drains it over MB bits at a time
// while counting cycles from the start pulse to the last beat. Sweeping MB
// against N and klen measures the knee -- the bus width past which adding wire
// buys nothing -- and that knee is the boundary, measured instead of modelled.
//
// Everything the probe does is deterministic, and the stimulus is a closed-form
// pattern rather than a ROM, so a testbench can compute the expected answer for
// any N without carrying vectors, and a die can be checked against it by
// reading the same numbers back out.
//
//   A[i][k] = i*3 + k*5 + 1        (signed, W bits)
//   B[k][j] = k*7 - j*2 - 3        (signed, W bits)
//
// Cycle accounting, all of it counted rather than asserted:
//   feed      klen cycles of operands
//   drain     the wavefront travels 2N + klen - 2 cycles to retire C
//   readout   ceil(N*N*ACCW / MB) beats, one per cycle
//   total     from the start pulse to the last readout beat
// -----------------------------------------------------------------------------
module bl_probe #(
    parameter integer N    = 4,        // mesh side
    parameter integer W    = 8,        // operand width
    parameter integer ACCW = 32,       // accumulator width
    parameter integer MB   = 32,       // readout bus width, must divide N*N*ACCW
    parameter integer KLEN = 8         // taps per frame
) (
    input  wire              clk,
    input  wire              rst_n,
    input  wire              start,        // one cycle: begin a frame
    output wire [MB-1:0]     dout,         // readout beats
    output wire              dout_valid,
    output wire              busy,
    output wire              done,         // pulses one cycle after the last beat
    output wire [15:0]       cyc_total,    // start pulse to last readout beat
    output wire [15:0]       cyc_drain,    // start pulse to out_valid
    output wire [15:0]       beats,        // readout beats used
    input  wire [15:0]       rd_idx,        // byte index into the captured frame
    output wire [7:0]        rd_byte        // cap[rd_idx*8 +: 8], for a host with an 8-bit port
);
    localparam integer AW  = N*N*ACCW;
    localparam integer NBEAT = AW / MB;
    localparam integer LAT = 2*N + KLEN - 2;

    initial begin
        if (AW % MB != 0) begin
            $display("bl_probe: MB=%0d does not divide N*N*ACCW=%0d", MB, AW);
            $finish;
        end
        if (KLEN < N) begin
            $display("bl_probe: KLEN=%0d < N=%0d, the frame would drop taps", KLEN, N);
            $finish;
        end
    end

    // ------------------------------------------------------------- stimulus
    function signed [W-1:0] a_val(input integer i, input integer k);
        a_val = (i*3 + k*5 + 1);
    endfunction

    function signed [W-1:0] b_val(input integer k, input integer j);
        b_val = (k*7 - j*2 - 3);
    endfunction

    reg [15:0] tap;
    reg [15:0] cyc;
    reg        running;

    wire feed = running && (tap < KLEN[15:0]);

    genvar gi, gj;
    wire [N*W-1:0] a_col;
    wire [N*W-1:0] b_row;
    // Zeros, not the frozen last tap, once the frame is fed. The array keeps its
    // forwarding enable up while the wavefront drains, so whatever sits on the bus
    // keeps multiplying into every accumulator it reaches: leaving tap 8 on a_col
    // added pattern(8) once per drain cycle to all four diagonals, and the first
    // version of this probe failed its own check because of it.
    generate
        for (gi = 0; gi < N; gi = gi + 1) begin : g_a
            assign a_col[gi*W +: W] = feed ? a_val(gi, tap) : {W{1'b0}};
        end
        for (gj = 0; gj < N; gj = gj + 1) begin : g_b
            assign b_row[gj*W +: W] = feed ? b_val(tap, gj) : {W{1'b0}};
        end
    endgenerate

    wire [AW-1:0] c_flat;
    wire          out_valid;

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) mesh (
        .clk(clk), .rst_n(rst_n), .start(start), .klen(KLEN[15:0]),
        .in_valid(feed), .a_col(a_col), .b_row(b_row),
        .c_flat(c_flat), .out_valid(out_valid)
    );

    // -------------------------------------------------------------- capture
    reg [AW-1:0] cap;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)       cap <= {AW{1'b0}};
        else if (out_valid) cap <= c_flat;
    end

    // --------------------------------------------------------- readout bus
    reg [15:0] beat;
    reg        draining;
    reg [15:0] cyc_drain_r, cyc_total_r, beats_r;
    reg        done_r;

    assign dout       = cap[beat*MB +: MB];
    assign dout_valid = draining;
    assign busy       = running;
    assign done       = done_r;
    assign cyc_total  = cyc_total_r;
    assign cyc_drain  = cyc_drain_r;
    assign beats      = beats_r;
    assign rd_byte    = cap[rd_idx*8 +: 8];

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            tap <= 16'd0; cyc <= 16'd0; running <= 1'b0;
            beat <= 16'd0; draining <= 1'b0;
            cyc_drain_r <= 16'd0; cyc_total_r <= 16'd0; beats_r <= 16'd0;
            done_r <= 1'b0;
        end else begin
            done_r <= 1'b0;

            if (start) begin
                running     <= 1'b1;
                draining    <= 1'b0;
                tap         <= 16'd0;
                beat        <= 16'd0;
                cyc         <= 16'd0;
                cyc_total_r <= 16'd0;
                cyc_drain_r <= 16'd0;
                beats_r     <= 16'd0;
            end else if (running) begin
                cyc <= cyc + 16'd1;
                if (feed) tap <= tap + 16'd1;

                if (out_valid && !draining) begin
                    // the wavefront has retired: every element of C is in cap, and the
                    // rest of this frame is the readout bus and nothing else
                    draining    <= 1'b1;
                    beat        <= 16'd0;
                    cyc_drain_r <= cyc;
                end else if (draining) begin
                    if (beat == NBEAT[15:0] - 16'd1) begin
                        draining    <= 1'b0;
                        running     <= 1'b0;
                        done_r      <= 1'b1;
                        cyc_total_r <= cyc;
                        beats_r     <= beat + 16'd1;
                    end else begin
                        beat <= beat + 16'd1;
                    end
                end
            end
        end
    end
endmodule
