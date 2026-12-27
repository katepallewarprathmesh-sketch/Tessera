`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// npu_top.v -- the whole datapath: sequencer, activation store, fetch, mesh,
//              requantisation, and the classifier readout.
//
// What changed from the tile engine this replaces, and why
// ------------------------------------------------------
// The previous top could run one tile per start pulse and nothing else. Three
// problems made a full network run impossible:
//
//   1. the A operand path fed tap i of the current pixel to lane i. The mesh does
//      its own skewing internally, so it needs the same tap for every lane, one
//      pixel per lane. The old front end could not present a matrix column.
//   2. the timer and the mesh disagreed about how long a tile takes, so a tile
//      would have been cut short and the accumulators read while still moving.
//   3. the activation buffers were write only, so layer n+1 had nothing to read.
//
// The fetch below issues a whole A column per cycle out of the activation store
// and reads the matching weight row. Both are synchronous, so the address for tap
// k is issued one cycle before the mesh consumes it, which is what an SRAM needs
// and what the memory model in MEMORY.md charges for.
//
// Layer geometry, all runtime values of the sequencer:
//
//   conv1  A[i][k] = image[i/36][ (k/3), (k%3) ] shifted to pixel i       K = 9
//   conv2  A[i][k] = conv1out[ i/16 ][ (k%9)/3, (k%9)%3 ][ k/9 ]          K = 72
//   dense  A[i][k] = conv2out[ i ][ k ]                                  K = 128
//
// The classifier's ten logits are kept in a separate file at full fixed point
// width, because rounding them to whole numbers creates ties between classes.
// -----------------------------------------------------------------------------
module npu_top #(
    parameter integer N     = 8,
    parameter integer W     = 8,
    parameter integer ACCW  = 32,
    parameter integer IMG   = 8,
    parameter integer MAP   = 6,           // conv1 output map is MAP x MAP
    parameter integer MAP2  = 4,           // conv2 output map is MAP2 x MAP2
    parameter integer CH    = 8,           // channels, also the filter count
    parameter integer NC    = 10,          // classes
    parameter integer OW    = 48,          // classifier fixed point width
    parameter integer BIASW = 32,
    parameter integer SCW   = 20,
    parameter integer WMEM  = 4096,
    parameter integer AMEM  = 4096
) (
    input  wire                     clk,
    input  wire                     rst_n,
    // ---- host: weight store -------------------------------------------------
    input  wire                     w_load,
    input  wire signed [W-1:0]      w_din,
    input  wire [15:0]              w_addr,
    // ---- host: activation store --------------------------------------------
    input  wire                     a_load,
    input  wire signed [W-1:0]      a_din,
    input  wire [15:0]              a_addr,
    // ---- host: requantisation parameters, 3 layers x 16 channels -----------
    input  wire                     p_load,
    input  wire [5:0]               p_addr,
    input  wire signed [BIASW-1:0]  p_bias,
    input  wire [SCW-1:0]           p_scale,
    input  wire [5:0]               p_shift,
    input  wire                     p_relu,
    input  wire                     p_noshift,
    input  wire signed [OW-1:0]     p_sat,
    // ---- run ----------------------------------------------------------------
    input  wire                     run,        // pulse: execute the network
    output wire                     busy,
    output wire                     done,       // pulse: all three layers done
    // ---- readout ------------------------------------------------------------
    input  wire [5:0]               lo_addr,    // classifier logit file, 80 entries
    output wire signed [OW-1:0]     lo_data,
    input  wire [11:0]              ba_addr,    // activation store inspection
    output wire signed [W-1:0]      ba_data,
    output wire [15:0]              ba_debug,
    // ---- counters -----------------------------------------------------------
    output wire [31:0]              cyc_total,
    output wire [15:0]              tiles_done,
    output wire [31:0]              zero_ops,
    output wire [15:0]              tile_cycles,
    output wire [95:0]              layer_cycles,   // one 32 bit counter per layer
    output wire [31:0]              requant_cycles
);
    localparam integer PIX_CONV1 = 8 * MAP * MAP;
    localparam integer PIX_CONV2 = 8 * MAP2 * MAP2;

    // ------------------------------------------------------------ weight store
    reg signed [W-1:0] wbuf [0:WMEM-1];
    always @(posedge clk) if (w_load) wbuf[w_addr] <= w_din;

    // -------------------------------------------------------- activation store
    wire [N*12-1:0] a_ro, a_wo;
    wire [15:0]     rows, cols, klen, w_base;
    wire [1:0]      layer_id, mode;
    wire [3:0]      class_base;
    wire            t_start, tile_done;

    layer_seq #(.N(N), .IMG(IMG), .MAP(MAP), .MAP2(MAP2), .CH(CH), .NC(NC)) u_seq (
        .clk(clk), .rst_n(rst_n), .run(run), .tile_done(tile_done),
        .t_start(t_start), .layer_id(layer_id), .rows(rows), .cols(cols), .klen(klen),
        .w_base(w_base), .a_ro(a_ro), .a_wo(a_wo), .class_base(class_base), .mode(mode),
        .busy(busy), .done(done), .tile_count(tiles_done)
    );

    // ---------------------------------------------------------------- tile clock
    wire [15:0] cyc_i;
    wire        mesh_busy, mesh_done;
    // The mesh retires at 2N + klen - 2 whatever the live tile shape is, so the
    // timer must count to the same place or the tile is cut short. This was the
    // second defect found in the old top.
    deep_acc #(.N(N)) u_timer (
        .clk(clk), .rst_n(rst_n), .start(t_start),
        .rows(rows), .cols(cols), .klen(klen),
        .cyc(cyc_i), .busy(mesh_busy), .done(mesh_done), .total_len(tile_cycles)
    );

    // ------------------------------------------------------------- tap address
    // Combinational, not registered: the store samples its address on the clock
    // edge, so the address for tap k has to be on the wires during the cycle that
    // ends one before the mesh consumes tap k. Registering it here instead puts
    // the whole fetch one cycle late, which is the mistake this comment marks.
    wire [15:0] tap_issue = t_start ? 16'd0
                          : ((cyc_i + 16'd1 < klen) ? (cyc_i + 16'd1) : (klen - 16'd1));

    // window offset of the tap, per layer geometry
    reg [11:0] tap_off;
    always @(*) begin
        case (mode)
            2'd0:    tap_off = (tap_issue / 3) * IMG + (tap_issue % 3);
            // conv2's tap order is the one the weights were trained in: ky major,
            // then kx, then channel. index = ky*24 + kx*8 + c, not c*9 + ky*3 + kx.
            2'd1:    tap_off = (tap_issue / (3 * CH)) * (MAP * CH)
                               + ((tap_issue % (3 * CH)) / CH) * CH
                               + (tap_issue % CH);
            default: tap_off = tap_issue[11:0];
        endcase
    end

    wire [N*12-1:0] a_raddr;
    genvar i;
    generate
        for (i = 0; i < N; i = i + 1) begin : g_raddr
            assign a_raddr[i*12 +: 12] = a_ro[i*12 +: 12] + tap_off;
        end
    endgenerate

    wire [N*W-1:0] a_col;                       // registered out of the store
    wire [N-1:0]   a_we;
    wire [N*12-1:0] a_waddr;
    wire [N*W-1:0] a_wdata;

    act_mem #(.W(W), .AW(12), .DEPTH(AMEM), .LANES(N)) u_act (
        .clk(clk),
        .h_load(a_load), .h_addr(a_addr[11:0]), .h_data(a_din),
        .we(a_we), .w_addr(a_waddr), .w_data(a_wdata),
        .r_addr(a_raddr), .r_data(a_col)
    );
    assign ba_data = u_act.mem[ba_addr];

    // ------------------------------------------------------------ weight column
    // One weight row per cycle, registered so it lands with the activation column.
    reg signed [W-1:0] b_row_q [0:N-1];
    integer j;
    always @(posedge clk) begin
        for (j = 0; j < N; j = j + 1)
            b_row_q[j] <= wbuf[w_base + tap_issue * N + j];
    end
    wire [N*W-1:0] b_row;
    generate
        for (i = 0; i < N; i = i + 1) begin : g_brow
            assign b_row[i*W +: W] = b_row_q[i];
        end
    endgenerate

    // --------------------------------------------------------------- the mesh
    wire [N*N*ACCW-1:0] c_flat;
    wire                mesh_valid;
    wire                in_valid = mesh_busy && (cyc_i < klen) && !t_start;

    // The mesh keeps its shift registers moving through the drain, so anything left
    // on the operand bus after the last tap is still multiplied and accumulated.
    // Outside the tap window the bus has to be zero, which is exactly what the tile
    // testbench does and what the RTL sweep in HARDWARE.md validated.
    wire [N*W-1:0] a_col_m = in_valid ? a_col : {N*W{1'b0}};
    wire [N*W-1:0] b_row_m = in_valid ? b_row : {N*W{1'b0}};

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) u_mesh (
        .clk(clk), .rst_n(rst_n), .start(t_start), .in_valid(in_valid), .klen(klen),
        .a_col(a_col_m), .b_row(b_row_m), .c_flat(c_flat), .out_valid(mesh_valid)
    );

    // ------------------------------------------------------- requant parameters
    reg signed [BIASW-1:0] pq_bias  [0:63];
    reg        [SCW-1:0]   pq_scale [0:63];
    reg        [5:0]       pq_shift [0:63];
    reg                    pq_relu  [0:2];
    reg                    pq_nosh  [0:2];
    reg signed [OW-1:0]    pq_sat   [0:2];
    always @(posedge clk) if (p_load) begin
        pq_bias[p_addr]  <= p_bias;
        pq_scale[p_addr] <= p_scale;
        pq_shift[p_addr] <= p_shift;
        if (p_addr[3:0] == 4'd0) begin
            pq_relu[p_addr[5:4]] <= p_relu;
            pq_nosh[p_addr[5:4]] <= p_noshift;
            pq_sat [p_addr[5:4]] <= p_sat;
        end
    end

    // ----------------------------------------------------------- requant stage
    // Eight lanes wide, one mesh row per cycle, so a tile costs N cycles here.
    reg        rq_run;
    reg [3:0]  rq_row;
    reg [N*N*ACCW-1:0] acc_hold;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rq_run   <= 1'b0;
            rq_row   <= 4'd0;
            acc_hold <= 0;
        end else if (mesh_valid) begin
            acc_hold <= c_flat;                 // freeze the frame before it clears
            rq_run   <= 1'b1;
            rq_row   <= 4'd0;
        end else if (rq_run) begin
            rq_row <= rq_row + 4'd1;
            if (rq_row == N - 1) rq_run <= 1'b0;
        end
    end

    wire rq_en = rq_run;
    wire [N*OW-1:0] rq_q;                        // one row of wide results

    generate
        for (i = 0; i < N; i = i + 1) begin : g_rq
            wire [3:0] chan = class_base + i[3:0];
            requant_unit #(.ACCW(ACCW), .W(W), .BIASW(BIASW), .SCW(SCW), .OW(OW)) u_rq (
                .clk(clk), .rst_n(rst_n), .en(rq_en),
                .relu(pq_relu[layer_id]), .no_shift(pq_nosh[layer_id]),
                .acc(acc_hold[(rq_row*N + i)*ACCW +: ACCW]),
                .bias(pq_bias[layer_id*16 + chan]),
                .scale_q(pq_scale[layer_id*16 + chan]),
                .scale_shift(pq_shift[layer_id*16 + chan]),
                .sat(pq_sat[layer_id]), .q(rq_q[i*OW +: OW])
            );
        end
    endgenerate

    // ------------------------------------------------------- write back results
    // The requantiser has a pipeline register, so the values on rq_q belong to the
    // row presented in the previous cycle, not the one rq_row now points at. The
    // write stage therefore carries the row index along with the data. Without it
    // every tile is written back one pixel late, which shows up as pixel p holding
    // pixel p-1 and the first pixel of each tile being zero.
    // Only the row index and the enable are delayed. The data is taken from rq_q
    // directly, because the requant unit's own output register has already delayed
    // it by a cycle: at cycle t the accumulator offered is row rq_row(t) and the
    // result appears on rq_q at t+1. Delaying the data as well would shift the write
    // by two rows; not delaying the index shifts it by one. Both were tried; the
    // pixel-by-pixel diff against the reference is what settled it.
    reg              wr_en;
    reg [3:0]        wr_row;
    reg [1:0]        wr_lay;
    reg [3:0]        wr_cbase;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_en <= 1'b0;
            wr_row <= 4'd0;
            wr_lay <= 2'd0;
            wr_cbase <= 4'd0;
        end else begin
            wr_en    <= rq_en;
            wr_row   <= rq_row;
            wr_lay   <= layer_id;
            wr_cbase <= class_base;
        end
    end

    generate
        for (i = 0; i < N; i = i + 1) begin : g_wr
            assign a_we[i]    = wr_en && (wr_lay != 2'd2) && (i < cols);
            assign a_waddr[i*12 +: 12] = a_wo[wr_row*12 +: 12] + i[11:0];
            assign a_wdata[i*W +: W]   = rq_q[i*OW +: W];
        end
    endgenerate

    reg signed [OW-1:0] logit [0:8*NC-1];
    assign lo_data = logit[lo_addr];
    integer wl;
    always @(posedge clk) begin
        if (wr_en && (wr_lay == 2'd2)) begin
            for (wl = 0; wl < N; wl = wl + 1)
                if (wr_cbase + wl < NC)
                    logit[wr_row*NC + wr_cbase + wl] <= rq_q[wl*OW +: OW];
        end
    end

    // ------------------------------------------------------------- tile handoff
    // The frame is consumed when the last requant row has been written back.
    reg rq_last;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) rq_last <= 1'b0;
        else        rq_last <= rq_en && (rq_row == N - 1);
    end
    assign tile_done = rq_last;

    // ------------------------------------------------------------- cycle count
    reg [31:0] cyc_cnt;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)     cyc_cnt <= 32'd0;
        else if (busy)  cyc_cnt <= cyc_cnt + 32'd1;
    end
    assign cyc_total = cyc_cnt;

    // Cycles spent with each layer owning the machine, and cycles spent in the
    // requantisation pipeline. These are measured counters, not estimates: the
    // corrected cycle report is built from them, and they are what shows that the
    // analytical model never charged for requantisation at all.
    reg [31:0] cyc_lay0, cyc_lay1, cyc_lay2, cyc_rq;
    assign layer_cycles   = {cyc_lay2, cyc_lay1, cyc_lay0};
    assign requant_cycles = cyc_rq;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cyc_lay0 <= 32'd0; cyc_lay1 <= 32'd0;
            cyc_lay2 <= 32'd0; cyc_rq   <= 32'd0;
        end else begin
            if (busy) begin
                if (layer_id == 2'd0) cyc_lay0 <= cyc_lay0 + 32'd1;
                if (layer_id == 2'd1) cyc_lay1 <= cyc_lay1 + 32'd1;
                if (layer_id == 2'd2) cyc_lay2 <= cyc_lay2 + 32'd1;
            end
            if (rq_en) cyc_rq <= cyc_rq + 32'd1;
        end
    end

    // multiplies whose activation or weight is zero. This is what a zero gate
    // would suppress, not a cycle saving, and it is labelled that way.
    reg [31:0] zcnt;
    integer zz;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) zcnt <= 32'd0;
        else if (in_valid) begin
            for (zz = 0; zz < N; zz = zz + 1)
                if (a_col[zz*W +: W] == 0 || b_row[zz*W +: W] == 0)
                    zcnt <= zcnt + 32'd1;
        end
    end
    assign zero_ops = zcnt;
endmodule
