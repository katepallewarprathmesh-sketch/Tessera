`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// systolic_array.v -- N x N output-stationary systolic MAC array.
//
// Computes C = A * B  (N x N, signed) for one tile per frame.
//
//   operand A : enters from the WEST, flows EAST   one PE per cycle
//   operand B : enters from the NORTH, flows SOUTH one PE per cycle
//   C[i][j]   : lives in PE(i,j)'s accumulator, read out when the wavefront exits
//
// Because PE(i,j) needs A[i][k] and B[k][j] on the SAME cycle, the two input
// streams are *skewed* against each other: row i is delayed i cycles, column j
// is delayed j cycles.  Both operands then meet at PE(i,j) at cycle k + i + j.
//
// Cycle budget (0-indexed cycles):
//   feed k = 0 .. N-1                      -> N cycles
//   last k = N-1 must travel to PE(N-1,N-1) -> 2(N-1) more cycles
//   total LAT = 3N - 2 cycles for N^3 MACs
// -----------------------------------------------------------------------------
module systolic_array #(
    parameter integer N    = 8,
    parameter integer W    = 8,
    parameter integer ACCW = 32,
    parameter integer PIPE = 0     // 1 = pipelined MAC: one extra cycle of latency
) (
    input  wire                  clk,
    input  wire                  rst_n,
    input  wire                  start,      // 1-cycle pulse: begin a new tile
    input  wire [15:0]           klen,       // taps streamed this tile; 0 keeps 3N-2
    input  wire                  in_valid,   // operand stream valid (feed phase)
    input  wire [N*W-1:0]        a_col,      // a_col[i] = A[i][k]  (k-th column of A)
    input  wire [N*W-1:0]        b_row,      // b_row[j] = B[k][j]  (k-th row of B)
    output wire [N*N*ACCW-1:0]   c_flat,     // c_flat[(i*N+j)*ACCW +: ACCW] = C[i][j]
    output wire                  out_valid   // C is valid this cycle
);
    // The wavefront needs (N-1) to fill, klen-1 to stream and (N-1) to drain, plus
    // one to retire: 2N + klen - 2. The old constant 3N-2 is that formula evaluated
    // at klen = N, which is why a tile with K of 9 on an 8 by 8 mesh used to retire a
    // cycle early and drop its last tap. klen = 0 keeps the old behaviour so that a
    // testbench which does not drive it still sees 3N-2.
    localparam integer LAT = 3*N - 2;
    wire [15:0] lat_now = (klen == 16'd0) ? LAT[15:0] : (2*N + klen - 16'd2);
    // With the MAC pipelined the last product is registered in lat_now-1 and added in
    // lat_now, so the frame is one cycle later: the window grows by one and so does the
    // valid. PIPE = 0 reduces to the original expression exactly.
    wire [15:0] lat_pip = lat_now + PIPE[15:0];

    // ---------------------------------------------------------------- timing
    reg [15:0] cyc;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)     cyc <= 16'd0;
        else if (start) cyc <= 16'd0;
        else if (in_valid || cyc != 16'd0) cyc <= cyc + 16'd1;
    end

    wire en    = in_valid | (cyc != 16'd0) | start;   // array is live during a tile
    wire clear = (cyc == 16'd0);                      // frame boundary -> seed acc
    // Two windows, and the difference between them is the whole point of PIPE. The mesh's
    // wavefront runs on fwd_en, which must not change when the MAC is pipelined: an extra hop
    // of forwarding walks the operands one PE further and corrupts every downstream tile.
    // The accumulator gets exactly one more cycle to absorb the last registered product.
    wire fwd_en = en & (cyc < lat_now);
    wire acc_en = en & (cyc < lat_pip);

    assign out_valid = (cyc == lat_pip);

    // ------------------------------------------------------- operand unpacking
    wire signed [W-1:0] a_el [0:N-1];
    wire signed [W-1:0] b_el [0:N-1];

    genvar i, j;
    generate
        for (i = 0; i < N; i = i + 1) begin : g_unpack
            assign a_el[i] = a_col[i*W +: W];
            assign b_el[i] = b_row[i*W +: W];
        end
    endgenerate

    // --------------------------------------------------------- skew registers
    // a_sk[i*N + t] : t-th skew stage of A for row i     (row i delayed i cycles)
    // b_sk[j*N + t] : t-th skew stage of B for column j  (col j delayed j cycles)
    reg signed [W-1:0] a_sk [0:N*N-1];
    reg signed [W-1:0] b_sk [0:N*N-1];

    generate
        for (i = 0; i < N; i = i + 1) begin : g_skew_a
            integer s;
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    for (s = 0; s < N; s = s + 1) a_sk[i*N + s] <= {W{1'b0}};
                end else if (en) begin
                    a_sk[i*N] <= a_el[i];
                    for (s = 1; s < N; s = s + 1) a_sk[i*N + s] <= a_sk[i*N + s - 1];
                end
            end
        end
        for (j = 0; j < N; j = j + 1) begin : g_skew_b
            integer s;
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    for (s = 0; s < N; s = s + 1) b_sk[j*N + s] <= {W{1'b0}};
                end else if (en) begin
                    b_sk[j*N] <= b_el[j];
                    for (s = 1; s < N; s = s + 1) b_sk[j*N + s] <= b_sk[j*N + s - 1];
                end
            end
        end
    endgenerate

    // ------------------------------------------------------------ PE mesh nets
    wire signed [W-1:0]    a_h [0:N*N-1];   // a_h[i*N+j] : operand entering PE(i,j) from west
    wire signed [W-1:0]    b_v [0:N*N-1];   // b_v[i*N+j] : operand entering PE(i,j) from north
    wire signed [W-1:0]    pe_a[0:N*N-1];   // PE east outputs
    wire signed [W-1:0]    pe_b[0:N*N-1];   // PE south outputs
    wire signed [ACCW-1:0] acc [0:N*N-1];

    generate
        for (i = 0; i < N; i = i + 1) begin : g_row
            for (j = 0; j < N; j = j + 1) begin : g_col
                localparam integer IDX = i*N + j;

                // west edge: skewed A of this row; otherwise the PE to our west
                if (j == 0) begin : g_a_edge
                    if (i == 0) begin : g_a_edge0
                        assign a_h[IDX] = a_el[i];
                    end else begin : g_a_skew
                        assign a_h[IDX] = a_sk[i*N + (i-1)];
                    end
                end else begin : g_a_mesh
                    assign a_h[IDX] = pe_a[IDX-1];
                end

                // north edge: skewed B of this column; otherwise the PE above us
                if (i == 0) begin : g_b_edge
                    if (j == 0) begin : g_b_edge0
                        assign b_v[IDX] = b_el[j];
                    end else begin : g_b_skew
                        assign b_v[IDX] = b_sk[j*N + (j-1)];
                    end
                end else begin : g_b_mesh
                    assign b_v[IDX] = pe_b[IDX-N];
                end

                mac_pe #(.W(W), .ACCW(ACCW), .PIPE(PIPE)) u_pe (
                    .clk   (clk),
                    .rst_n (rst_n),
                    .en    (fwd_en),
                    .acc_en(acc_en),
                    .clear (clear),
                    .a_in  (a_h[IDX]),
                    .b_in  (b_v[IDX]),
                    .a_out (pe_a[IDX]),
                    .b_out (pe_b[IDX]),
                    .acc   (acc[IDX])
                );

                assign c_flat[IDX*ACCW +: ACCW] = acc[IDX];
            end
        end
    endgenerate
endmodule
