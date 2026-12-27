`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// layer_seq.v -- walks the three layers, one tile at a time.
//
// Before this existed npu_top ran exactly one tile per start pulse and the
// activation buffers were write only, so two layers could not run back to back
// and no mapping could be executed end to end.
//
// The sequencer owns the tile list and the addresses. For every tile it publishes
// the mesh geometry, the weight block base, and a per lane read and write offset
// into the activation store. Lane i of a tile owns one output pixel, and the
// offsets are the address of that pixel's first tap, so the fetch only has to add
// the tap's in window offset each cycle.
//
//   layer 0  conv1   288 pixels, 36 tiles of 8, K = 9     8 by 8 image  -> 6 by 6
//   layer 1  conv2   128 pixels, 16 tiles of 8, K = 72    6 by 6 by 8   -> 4 by 4
//   layer 2  dense     8 pixels,  2 tiles      K = 128    4 by 4 by 8   -> 10 classes
//
// The two dense tiles are 8 and then 2 columns wide, because the mesh has 8
// columns and there are 10 classes. The second tile reads a second weight block
// and writes classes 8 and 9.
// -----------------------------------------------------------------------------
module layer_seq #(
    parameter integer N     = 8,
    parameter integer IMG   = 8,
    parameter integer MAP   = 6,
    parameter integer MAP2  = 4,
    parameter integer CH    = 8,
    parameter integer NC    = 10,
    parameter integer A_IMG    = 0,      // input images, 8 x 64 bytes
    parameter integer A_CONV1  = 512,    // conv1 output, 8 x 288 bytes
    parameter integer A_CONV2  = 2816,   // conv2 output, 8 x 128 bytes
    parameter integer W_CONV1  = 0,
    parameter integer W_CONV2  = 128,
    parameter integer W_DENSA  = 1024,
    parameter integer W_DENSB  = 2048
) (
    input  wire                    clk,
    input  wire                    rst_n,
    input  wire                    run,          // pulse: execute the whole network
    input  wire                    tile_done,    // tile fully consumed, next may start
    output reg                     t_start,      // pulse to the mesh
    output reg  [1:0]              layer_id,
    output reg  [15:0]             rows,
    output reg  [15:0]             cols,
    output reg  [15:0]             klen,
    output reg  [15:0]             w_base,
    output reg  [N*12-1:0]         a_ro,         // per lane read offset
    output reg  [N*12-1:0]         a_wo,         // per lane write offset
    output reg  [3:0]              class_base,   // 0 or 8
    output reg  [1:0]              mode,         // 0 conv1, 1 conv2, 2 dense
    output reg                     busy,
    output reg                     done,
    output reg  [15:0]             tile_count,
    // ---- streaming buffer descriptors --------------------------------------
    // win_base/win_len: the line aligned span of the global activation store
    // that this tile reads.  w_len: the block of weights it reads, from w_base.
    output reg  [15:0]             win_base,
    output reg  [15:0]             win_len,
    output reg  [15:0]             w_len,
    // the same for the tile after this one, so the DMA can prefetch while the
    // mesh works. nxt_dep marks a tile that opens a layer: its inputs are still
    // being written back, so its fill cannot be prefetched.
    output reg  [15:0]             nxt_win_base,
    output reg  [15:0]             nxt_win_len,
    output reg  [15:0]             nxt_w_base,
    output reg  [15:0]             nxt_w_len,
    output reg                     nxt_valid,
    output reg                     nxt_dep
);
    localparam integer PIX_CONV1 = 8 * MAP * MAP;    // 288
    localparam integer PIX_CONV2 = 8 * MAP2 * MAP2;  // 128
    localparam integer T_CONV1 = PIX_CONV1 / N;      // 36
    localparam integer T_CONV2 = PIX_CONV2 / N;      // 16
    localparam integer T_DENSE = 2;

    reg [1:0]  lay;
    reg [15:0] tile;
    reg        started;

    // pixel p to the activation offsets of its first tap, as a function of layer
    function [11:0] ro_off(input [1:0] m, input [15:0] p);
        integer img, pos, py, px;
        begin
            if (m == 2'd0) begin
                img = p / (MAP * MAP);
                pos = p % (MAP * MAP);
                py  = pos / MAP;
                px  = pos % MAP;
                ro_off = A_IMG + img * (IMG * IMG) + py * IMG + px;
            end else if (m == 2'd1) begin
                img = p / (MAP2 * MAP2);
                pos = p % (MAP2 * MAP2);
                py  = pos / MAP2;
                px  = pos % MAP2;
                // conv1 output is y major, 6 wide, 8 channels deep
                ro_off = A_CONV1 + img * (MAP * MAP * CH) + py * (MAP * CH) + px * CH;
            end else begin
                ro_off = A_CONV2 + p * (MAP2 * MAP2 * CH);
            end
        end
    endfunction

    function [11:0] wo_off(input [1:0] m, input [15:0] p);
        integer img, pos, py, px;
        begin
            if (m == 2'd0) begin
                img = p / (MAP * MAP);
                pos = p % (MAP * MAP);
                py  = pos / MAP;
                px  = pos % MAP;
                // conv1 writes 6 by 6 by 8 into the conv1 region
                wo_off = A_CONV1 + img * (MAP * MAP * CH) + (py * MAP + px) * CH;
            end else if (m == 2'd1) begin
                img = p / (MAP2 * MAP2);
                pos = p % (MAP2 * MAP2);
                py  = pos / MAP2;
                px  = pos % MAP2;
                wo_off = A_CONV2 + img * (MAP2 * MAP2 * CH) + (py * MAP2 + px) * CH;
            end else begin
                wo_off = 12'd0;               // the classifier writes the logit file
            end
        end
    endfunction

    integer i;
    reg [15:0] p_base;

    // -----------------------------------------------------------------------
    // memory windows
    //
    // A tile fetches, for each of its eight lanes, the taps of one output pixel.
    // The span that covers all of them is [min over lanes of the first tap,
    // max over lanes of the first tap plus the deepest tap offset]. It is
    // rounded out to whole 8 word lines because the DMA moves whole lines.
    //
    // Written as functions rather than tasks: a task that assigned several
    // outputs would have to be called once for the current tile and once for the
    // next, and the register names would have to be passed by reference, which
    // Verilog-2001 does not do.
    // -----------------------------------------------------------------------

    function [15:0] tap_max(input [1:0] m);
        begin
            if (m == 2'd0)      tap_max = 2 * IMG + 2;                        // 18
            else if (m == 2'd1) tap_max = 2 * (MAP * CH) + 2 * CH + (CH - 1);  // 119
            else                tap_max = (N * 16) - 1;                        // 127
        end
    endfunction

    function [15:0] win_base_of(input [1:0] m, input [15:0] tl);
        integer lane;
        reg [15:0] mn, off;
        reg [15:0] pb;
        begin
            mn = 16'hFFFF;
            pb = (m == 2'd2) ? 16'd0 : (tl * N);
            for (lane = 0; lane < N; lane = lane + 1) begin
                off = ro_off(m, pb + lane);
                if (off < mn) mn = off;
            end
            win_base_of = mn & 16'hFFF8;
        end
    endfunction

    function [15:0] win_len_of(input [1:0] m, input [15:0] tl);
        integer lane;
        reg [15:0] mn, mx, off;
        reg [15:0] pb;
        begin
            mn = 16'hFFFF;
            mx = 16'd0;
            pb = (m == 2'd2) ? 16'd0 : (tl * N);
            for (lane = 0; lane < N; lane = lane + 1) begin
                off = ro_off(m, pb + lane);
                if (off < mn) mn = off;
                if (off > mx) mx = off;
            end
            mx = mx + tap_max(m);
            mn = mn & 16'hFFF8;
            win_len_of = ((mx - mn) + 16'd8) & 16'hFFF8;
        end
    endfunction

    function [15:0] wbase_of(input [1:0] m, input [15:0] tl);
        begin
            if (m == 2'd0)      wbase_of = W_CONV1;
            else if (m == 2'd1) wbase_of = W_CONV2;
            else                wbase_of = (tl == 16'd0) ? W_DENSA : W_DENSB;
        end
    endfunction

    function [15:0] wlen_of(input [1:0] m);
        begin
            if (m == 2'd0)      wlen_of = 9 * N;
            else if (m == 2'd1) wlen_of = 72 * N;
            else                wlen_of = 128 * N;
        end
    endfunction

    // the tile that follows (m, tl), and whether there is one
    function [1:0] after_m(input [1:0] m, input [15:0] tl);
        begin
            if (m == 2'd0 && tl == T_CONV1 - 1)      after_m = 2'd1;
            else if (m == 2'd1 && tl == T_CONV2 - 1) after_m = 2'd2;
            else                                     after_m = m;
        end
    endfunction

    function [15:0] after_t(input [1:0] m, input [15:0] tl);
        begin
            if ((m == 2'd0 && tl == T_CONV1 - 1) ||
                (m == 2'd1 && tl == T_CONV2 - 1))    after_t = 16'd0;
            else                                     after_t = tl + 16'd1;
        end
    endfunction

    function after_valid(input [1:0] m, input [15:0] tl);
        begin
            after_valid = !(m == 2'd2 && tl == T_DENSE - 1);
        end
    endfunction

    function after_dep(input [1:0] m, input [15:0] tl);
        begin
            after_dep = (m == 2'd0 && tl == T_CONV1 - 1) ||
                        (m == 2'd1 && tl == T_CONV2 - 1);
        end
    endfunction

    // The tile index has to be passed in. The registers below are non blocking,
    // so a task that read `tile` would still see the previous value and every
    // tile after the first would redo its predecessor's addresses.
    task load_tile(input [1:0] m, input [15:0] tl);
        begin
            p_base = (m == 2'd2) ? 16'd0 : (tl * N);
            for (i = 0; i < N; i = i + 1) begin
                a_ro[i*12 +: 12] = ro_off(m, p_base + i);
                a_wo[i*12 +: 12] = wo_off(m, p_base + i);
            end
            // descriptors for this tile and for the one after it
            win_base = win_base_of(m, tl);
            win_len  = win_len_of(m, tl);
            w_len    = wlen_of(m);
            nxt_win_base = win_base_of(after_m(m, tl), after_t(m, tl));
            nxt_win_len  = win_len_of(after_m(m, tl), after_t(m, tl));
            nxt_w_base   = wbase_of(after_m(m, tl), after_t(m, tl));
            nxt_w_len    = wlen_of(after_m(m, tl));
            nxt_valid    = after_valid(m, tl);
            nxt_dep      = after_dep(m, tl);
            case (m)
                2'd0: begin mode = 2'd0; rows = N; cols = 8; klen = 9;
                             w_base = W_CONV1; class_base = 4'd0; end
                2'd1: begin mode = 2'd1; rows = N; cols = 8; klen = 72;
                             w_base = W_CONV2; class_base = 4'd0; end
                default: begin
                    mode = 2'd2; rows = N; klen = 128;
                    if (tl == 0) begin cols = 8; w_base = W_DENSA; class_base = 4'd0; end
                    else         begin cols = 2; w_base = W_DENSB; class_base = 4'd8; end
                end
            endcase
        end
    endtask

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            t_start <= 1'b0; busy <= 1'b0; done <= 1'b0; started <= 1'b0;
            lay <= 2'd0; tile <= 16'd0; layer_id <= 2'd0; mode <= 2'd0;
            rows <= 16'd8; cols <= 16'd8; klen <= 16'd9; w_base <= 16'd0;
            class_base <= 4'd0; tile_count <= 16'd0; a_ro <= 0; a_wo <= 0;
            win_base <= 16'd0; win_len <= 16'd0; w_len <= 16'd0;
            nxt_win_base <= 16'd0; nxt_win_len <= 16'd0;
            nxt_w_base <= 16'd0; nxt_w_len <= 16'd0;
            nxt_valid <= 1'b0; nxt_dep <= 1'b0;
        end else begin
            done    <= 1'b0;
            t_start <= 1'b0;
            if (run && !busy) begin
                lay     <= 2'd0;
                tile    <= 16'd0;
                tile_count <= 16'd0;
                busy    <= 1'b1;
                started <= 1'b1;
                layer_id <= 2'd0;
                load_tile(2'd0, 16'd0);
                t_start <= 1'b1;
            end else if (busy && tile_done) begin
                tile_count <= tile_count + 16'd1;
                if ((lay == 2'd0 && tile == T_CONV1 - 1) ||
                    (lay == 2'd1 && tile == T_CONV2 - 1) ||
                    (lay == 2'd2 && tile == T_DENSE - 1)) begin
                    if (lay == 2'd2) begin
                        busy <= 1'b0;
                        done <= 1'b1;
                    end else begin
                        lay      <= lay + 2'd1;
                        layer_id <= lay + 2'd1;
                        tile     <= 16'd0;
                        load_tile(lay + 2'd1, 16'd0);
                        t_start  <= 1'b1;
                    end
                end else begin
                    tile <= tile + 16'd1;
                    load_tile(lay, tile + 16'd1);
                    t_start <= 1'b1;
                end
            end
        end
    end
endmodule
