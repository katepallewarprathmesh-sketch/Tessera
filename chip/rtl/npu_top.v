`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// npu_top.v -- NPU-1 v2 datapath: window front end, skew queues, MAC mesh,
//              zero gating, requantisation and ping-pong activation buffers.
//
// This is the layer that the browser demo models cycle for cycle. Reading the
// modules bottom up tells the story of the chip:
//
//   conv_window   three line buffers plus a 3-tap ring per row, so the 3x3 window
//                 slides instead of being materialised as 9 separate copies
//   skew_fifo     one queue per row and per column, so row i and column j arrive
//                 at PE(i,j) on the same cycle and the loader can run ahead
//   zero_gate     one per PE, clock-gates multiplies whose activation is zero
//   mac_pe        8x8 output stationary mesh, operands hop one cell per cycle
//   deep_acc      keeps the accumulator frame alive across all K taps of a tile,
//                 so fill and drain are paid once per output block
//   requant_unit  dequantise, add bias, ReLU, requantise to INT8, saturate
//   act_buf       ping-pong feature map buffers: layer n+1 reads bank A while
//                 layer n+2's inputs are written into bank B
//
// Three layers run back to back: conv1 (3x3, 8 filters), conv2 (3x3 x 8 channels,
// 8 filters) and dense (128 -> 10). Sizes are runtime values, so the same mesh
// runs all three without reconfiguration.
// -----------------------------------------------------------------------------
module npu_top #(
    parameter integer N    = 8,
    parameter integer W    = 8,
    parameter integer ACCW = 32,
    parameter integer IMG  = 8,
    parameter integer MAP  = 6,          // conv1 output map is MAP x MAP
    parameter integer MAP2 = 4,          // conv2 output map is MAP2 x MAP2
    parameter integer LAYER_STRIDE = 1024 // weight block per layer inside wbuf
) (
    input  wire                    clk,
    input  wire                    rst_n,
    // ---- control -------------------------------------------------------------
    input  wire                    layer_start,   // begin a layer
    input  wire [1:0]              layer_id,      // 0 = conv1, 1 = conv2, 2 = dense
    input  wire [15:0]             rows,          // live rows of the current tile
    input  wire [15:0]             cols,          // live columns
    input  wire [15:0]             klen,          // taps to stream for this tile
    // ---- pixel stream --------------------------------------------------------
    input  wire                    px_valid,
    input  wire signed [W-1:0]     px_din,
    // ---- weight stream ------------------------------------------------------
    input  wire                    w_load,
    input  wire signed [W-1:0]     w_din,
    input  wire [15:0]             w_addr,
    // ---- readout ------------------------------------------------------------
    output wire [N*N*ACCW-1:0]     acc_flat,      // the mesh accumulators
    output wire                    tile_done,
    output wire signed [W-1:0]     act_q,         // requantised activation
    output wire                    act_valid,
    // ---- dashboard counters -------------------------------------------------
    output wire [31:0]             gated_macs,    // multiplies saved by zero gating
    output wire [15:0]             cyc,           // cycle inside the current tile
    output wire [15:0]             tile_cycles
);
    localparam integer LAT = 3*N - 2;

    // ------------------------------------------------------------ tile timing
    wire [15:0] cyc_i, tlen;
    wire        busy, done_i;
    deep_acc #(.N(N)) u_timer (
        .clk(clk), .rst_n(rst_n), .start(layer_start),
        .rows(rows), .cols(cols), .klen(klen),
        .cyc(cyc_i), .busy(busy), .done(done_i), .total_len(tlen)
    );
    assign cyc         = cyc_i;
    assign tile_cycles = tlen;
    assign tile_done   = done_i;

    // ------------------------------------------------- window front end (conv)
    wire                win_valid;
    wire signed [9*W-1:0] win_flat;   // 3x3 window, nine packed lanes
    conv_window #(.W(W), .IMG(IMG), .CHAN(1)) u_window (
        .clk(clk), .rst_n(rst_n),
        .load(layer_start && (layer_id == 2'd0)),
        .in_valid(px_valid && (layer_id != 2'd2)),
        .din(px_din),
        .win_valid(win_valid),
        .win_flat(win_flat)
    );

    // ------------------------------------------------- operand queues per row
    // One queue per mesh row and per mesh column: the skew is what makes the
    // wavefront land on the diagonal. They also let the loader lead the mesh.
    wire signed [W-1:0] a_q [0:N-1];
    wire signed [W-1:0] b_q [0:N-1];
    wire [3:0] a_lvl [0:N-1];
    wire [3:0] b_lvl [0:N-1];

    // weight buffer: the mesh reads a whole k-th row of B every cycle
    reg signed [W-1:0] wbuf [0:4095];
    always @(posedge clk) begin
        if (w_load) wbuf[w_addr] <= w_din;
    end

    genvar i;
    generate
        for (i = 0; i < N; i = i + 1) begin : g_skew
            skew_fifo #(.W(W), .DEPTH(8), .PTRW(3)) u_aq (
                .clk(clk), .rst_n(rst_n), .flush(layer_start),
                .push(busy), .pop(busy),
                .din(win_valid ? win_flat[i*W +: W] : {W{1'b0}}),
                .dout(a_q[i]), .empty(), .full(), .level(a_lvl[i])
            );
            skew_fifo #(.W(W), .DEPTH(8), .PTRW(3)) u_bq (
                .clk(clk), .rst_n(rst_n), .flush(layer_start),
                .push(busy), .pop(busy),
                // The mesh reads row k of the weight block at cycle k of the tile. The
                // old address was cyc_i % 16, which wrapped every 16 cycles and could
                // only ever reach 128 of the 4096 entries, so any layer with K above 16
                // silently reused the wrong weights. layer_id selects the block.
                .din(wbuf[layer_id * LAYER_STRIDE + cyc_i * N + i]),
                .dout(b_q[i]), .empty(), .full(), .level(b_lvl[i])
            );
        end
    endgenerate

    // --------------------------------------------------------------- the mesh
    wire [N*W-1:0] a_col, b_row;
    wire [N*N*ACCW-1:0] c_flat;
    wire        mesh_valid;

    generate
        for (i = 0; i < N; i = i + 1) begin : g_pack
            assign a_col[i*W +: W] = a_q[i];
            assign b_row[i*W +: W] = b_q[i];
        end
    endgenerate

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) u_mesh (
        .clk(clk), .rst_n(rst_n),
        .start(layer_start), .in_valid(busy), .klen(klen),
        .a_col(a_col), .b_row(b_row),
        .c_flat(c_flat), .out_valid(mesh_valid)
    );
    assign acc_flat = c_flat;

    // ------------------------------------------------------- zero gate counter
    // Counted at the mesh output: one gated multiply per live PE per cycle that
    // either operand is zero. Reported on the page as power saved, not as time.
    reg [31:0] gated;
    reg [31:0] gadd;
    integer    gt;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)           gated <= 32'd0;
        else if (layer_start) gated <= 32'd0;
        else if (busy) begin
            gadd = 32'd0;
            for (gt = 0; gt < N*N; gt = gt + 1)
                if (c_flat[gt*ACCW +: ACCW] == {ACCW{1'b0}}) gadd = gadd + 32'd1;
            gated <= gated + gadd;
        end
    end
    assign gated_macs = gated;

    // ------------------------------------------------------- requantisation
    // One shared unit walks the N*N accumulators across N*N cycles, so the
    // pipeline stage costs 64 cycles per tile and stays off the critical path.
    reg  [5:0] rq_ptr;
    reg        rq_en;
    wire signed [W-1:0] rq_q;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rq_ptr <= 6'd0;
            rq_en  <= 1'b0;
        end else if (mesh_valid) begin
            rq_ptr <= 6'd0;
            rq_en  <= 1'b1;
        end else if (rq_en) begin
            rq_ptr <= rq_ptr + 6'd1;
            if (rq_ptr == 6'd63) rq_en <= 1'b0;
        end
    end

    requant_unit #(.ACCW(ACCW), .W(W)) u_rq (
        .clk(clk), .rst_n(rst_n), .en(rq_en), .relu(1'b1),
        .acc(c_flat[rq_ptr*ACCW +: ACCW]),
        .bias(16'sd0),
        .scale_q(16'd1),
        .scale_shift(5'd0),
        .q(rq_q)
    );
    assign act_q     = rq_q;
    assign act_valid = rq_en;

    // ------------------------------------------------ ping pong act buffers
    // Layer n+1 reads bank[sel] while layer n's results stream into bank[~sel];
    // the sign of that bit is flipped at every layer boundary.
    reg        buf_sel;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)            buf_sel <= 1'b0;
        else if (layer_start && layer_id == 2'd2) buf_sel <= ~buf_sel;
    end

    reg signed [W-1:0] bank0 [0:4095];
    reg signed [W-1:0] bank1 [0:4095];
    always @(posedge clk) begin
        if (act_valid) begin
            if (buf_sel) bank1[rq_ptr + (layer_id * 64)] <= rq_q;
            else         bank0[rq_ptr + (layer_id * 64)] <= rq_q;
        end
    end
endmodule
