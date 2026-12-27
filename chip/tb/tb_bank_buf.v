`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_bank_buf.v -- does the banked buffer serve the three real access patterns,
//                  and do the conflict counters agree with hand counted values?
//
// The point of this bench is that the three layers of this network do not have the
// same access pattern, and a banked store that is fine for one is not automatically
// fine for the others:
//
//   conv1   eight consecutive pixels, taps one word apart   -> lanes one word apart
//   conv2   eight consecutive pixels on a 6 wide map        -> lanes 8 and 48 words
//                                                             apart, so lines
//                                                             {0,1,2,3,6,7,8,9}
//   dense   eight images, same pixel                        -> lanes 128 words apart
//
// The check is not "does it run" but "is the data the data that was put in", lane by
// lane, for every pattern, plus the conflict count each pattern must produce for a
// given bank count. The source memory here is a plain function of the address, so the
// expected value of every lane is known without a reference model.
// -----------------------------------------------------------------------------
module tb_bank_buf;
    localparam integer W     = 8;
    localparam integer LINE  = 8;
    localparam integer LANES = 8;
    localparam integer LINES = 128;

    reg clk = 0, rst_n = 0;
    always #5 clk = ~clk;

    // ---- device under test ---------------------------------------------------
    reg               f_we = 0;
    reg  [15:0]       f_line = 0;
    reg  [LINE*W-1:0] f_data = 0;
    reg               f_done = 0;
    reg               r_en = 1, cnt_en = 1;
    reg  [LANES*16-1:0] r_addr = 0;
    wire [LANES*W-1:0]  r_data;
    wire [LANES-1:0]    r_valid;
    reg  [2:0]        shift_sel = 0;
    reg               swap = 0, prime = 0;
    wire              front, ready;
    wire [15:0]       fill_lines;
    wire [31:0]       conflicts, oob, reads;

    bank_buf #(.W(W), .LINE(LINE), .BANKS(16), .LINES(LINES), .LANES(LANES), .DBUF(1))
    dut16 (
        .clk(clk), .rst_n(rst_n),
        .f_we(f_we), .f_line(f_line), .f_data(f_data), .f_done(f_done),
        .r_en(r_en), .cnt_en(cnt_en), .r_addr(r_addr), .r_data(r_data), .r_valid(r_valid),
        .shift_sel(shift_sel), .swap(swap), .prime(prime),
        .front(front), .fill_lines(fill_lines), .ready(ready),
        .conflicts(conflicts), .oob(oob), .reads(reads));

    // a second instance with half the banks, to show the counter catching what the
    // geometry cannot serve
    wire [LANES*W-1:0] r_data8;
    wire [31:0] conflicts8, oob8;
    reg  [LANES*16-1:0] r_addr8 = 0;
    reg               f_we8 = 0;
    reg  [15:0]       f_line8 = 0;
    reg  [LINE*W-1:0] f_data8 = 0;
    reg               f_done8 = 0, swap8 = 0, prime8 = 0;

    bank_buf #(.W(W), .LINE(LINE), .BANKS(8), .LINES(LINES), .LANES(LANES), .DBUF(1))
    dut8 (
        .clk(clk), .rst_n(rst_n),
        .f_we(f_we8), .f_line(f_line8), .f_data(f_data8), .f_done(f_done8),
        .r_en(1'b1), .cnt_en(1'b1), .r_addr(r_addr8), .r_data(r_data8),
        .r_valid(),
        .shift_sel(shift_sel), .swap(swap8), .prime(prime8),
        .front(), .fill_lines(), .ready(),
        .conflicts(conflicts8), .oob(oob8), .reads());

    // ---- the source memory, known in closed form -----------------------------
    // address a holds (a*29 + 11) mod 251, so no two nearby addresses collide and
    // every byte is checkable
    function [7:0] src(input integer a);
        integer v;
        begin
            v = (a * 29 + 11) % 251;
            src = v[7:0];
        end
    endfunction

    integer errors = 0;
    integer checks = 0;
    integer i, l;
    // the lanes of the fetch under test, held in one array because this Icarus
    // build does not pass long argument lists to a task faithfully
    integer offs [0:LANES-1];

    task fill_window(input integer nlines, input integer base_word);
        integer k, w;
        begin
            for (k = 0; k < nlines; k = k + 1) begin
                f_we   = 1;
                f_line = k[15:0];
                for (w = 0; w < LINE; w = w + 1)
                    f_data[w*W +: W] = src(base_word + k * LINE + w);
                // drive mid cycle, never in the same time step as the edge it is
                // meant for, or the line index and the line data race and the fill
                // writes one line's bytes at the next line's address
                @(posedge clk);
                #1;
            end
            f_we = 0;
            @(posedge clk);
            #1;
            f_done = 1;
            @(posedge clk);
            #1;
            f_done = 0;
            @(posedge clk);
            #1;
        end
    endtask

    // read one cycle of lanes from offs[] and check every lane against the source
    task check_fetch(input integer base_word);
        begin
            for (l = 0; l < LANES; l = l + 1)
                r_addr[l*16 +: 16] = offs[l][15:0];
            // two edges: the addresses settle in one cycle and the register output
            // is sampled in the next. Sampling after a single edge left the check
            // reading the previous fetch's data, which looks exactly like a mapping
            // error and is not one.
            @(posedge clk);
            #1;
            for (l = 0; l < LANES; l = l + 1) begin
                checks = checks + 1;
                if (r_data[l*W +: W] !== src(base_word + offs[l])) begin
                    errors = errors + 1;
                    if (errors < 8)
                        $display("  MISMATCH lane %0d addr %0d got %0d want %0d",
                                 l, offs[l], r_data[l*W +: W],
                                 src(base_word + offs[l]));
                end
            end
        end
    endtask

    integer c0;
    initial begin
        $dumpfile("/tmp/bank_buf.vcd");
        $dumpvars(0, tb_bank_buf);
        repeat (3) @(posedge clk);
        rst_n = 1;
        @(posedge clk);
        #1;

        // ------------------------------------------------ conv1 pattern, shift 0
        // eight consecutive pixels: all eight lanes land inside one or two lines
        shift_sel = 0;
        prime = 1;                       // the first fill lands in the front buffer
        fill_window(16, 0);              // conv2's widest fetch reaches line 9
        prime = 0;
        c0 = conflicts;
        for (l = 0; l < LANES; l = l + 1) offs[l] = 10 + l;
        check_fetch(0);
        $display("conv1  pattern: conflicts %0d, lines resident %0d",
                 conflicts - c0, fill_lines);
        if (conflicts - c0 != 0) begin
            errors = errors + 1;
            $display("  expected 0 conflicts: the eight lanes span two lines at most");
        end
        if (fill_lines != 16) begin
            errors = errors + 1;
            $display("  expected 16 lines resident, got %0d", fill_lines);
        end

        // ------------------------------------------------ conv2 pattern, shift 0
        // eight pixels of a 6 wide map: line numbers 0,1,2,3,6,7,8,9
        c0 = conflicts;
        offs[0] = 0;  offs[1] = 8;  offs[2] = 16; offs[3] = 24;
        offs[4] = 48; offs[5] = 56; offs[6] = 64; offs[7] = 72;
        check_fetch(0);
        $display("conv2  pattern: conflicts %0d (16 banks)", conflicts - c0);
        if (conflicts - c0 != 0) begin
            errors = errors + 1;
            $display("  expected 0 conflicts: lines 0..9 differ in low four bits");
        end
        // the same fetch on the eight bank instance collides twice: lines 0 and 8
        // share a bank, as do 1 and 9
        for (l = 0; l < LANES; l = l + 1)
            r_addr8[l*16 +: 16] = (l == 0) ? 16'd0 : (l == 1) ? 16'd8 : (l == 2) ? 16'd16 :
                                  (l == 3) ? 16'd24 : (l == 4) ? 16'd48 : (l == 5) ? 16'd56 :
                                  (l == 6) ? 16'd64 : 16'd72;
        c0 = conflicts8;
        @(posedge clk); #1;
        $display("conv2  pattern: conflicts %0d (8 banks)", conflicts8 - c0);
        if (conflicts8 - c0 != 2) begin
            errors = errors + 1;
            $display("  expected 2 conflicts, got %0d", conflicts8 - c0);
        end

        // ------------------------------------------------ dense pattern, shift 3
        // eight images, lanes 128 words apart, so sixteen lines apart
        shift_sel = 3;
        prime = 1;
        fill_window(120, 0);             // dense's widest fetch reaches line 127
        prime = 0;
        c0 = conflicts;
        for (l = 0; l < LANES; l = l + 1) offs[l] = l * 128;
        check_fetch(0);
        $display("dense  pattern: conflicts %0d", conflicts - c0);
        if (conflicts - c0 != 0) begin
            errors = errors + 1;
            $display("  expected 0 conflicts: shift 3 separates lanes 16 lines apart");
        end

        // ------------------------------------------------- the tap walk, conv1
        // the real fetch walks the tap offset while the lanes stay fixed, so run a
        // whole tile worth of fetches and check every lane of every cycle
        shift_sel = 0;
        prime = 1;
        fill_window(16, 0);
        prime = 0;
        for (i = 0; i < 19; i = i + 1) begin
            r_addr[0*16 +: 16] = i;       r_addr[1*16 +: 16] = i + 1;
            r_addr[2*16 +: 16] = i + 2;   r_addr[3*16 +: 16] = i + 3;
            r_addr[4*16 +: 16] = i + 4;   r_addr[5*16 +: 16] = i + 5;
            r_addr[6*16 +: 16] = i + 6;   r_addr[7*16 +: 16] = i + 7;
            @(posedge clk); #1;
            for (l = 0; l < LANES; l = l + 1) begin
                checks = checks + 1;
                if (r_data[l*W +: W] !== src(i + l)) begin
                    errors = errors + 1;
                    if (errors < 12)
                        $display("  TAP MISMATCH tap %0d lane %0d got %0d want %0d",
                                 i, l, r_data[l*W +: W], src(i + l));
                end
            end
        end
        $display("tap walk: 19 taps x 8 lanes = %0d fetches checked", 19 * 8);

        // ------------------------------------- ping pong: fill the other buffer
        // write the back buffer while the front is read. The front must not move.
        swap = 1;
        @(posedge clk);
        swap = 0;
        @(posedge clk);
        fill_window(16, 1000);           // into the back buffer
        @(posedge clk);
        for (l = 0; l < LANES; l = l + 1)
            r_addr[l*16 +: 16] = (l < 4) ? 16'd10 + l : 16'd40 + l;
        @(posedge clk); #1;
        // the front still holds the first window, so the source base is still 0
        for (l = 0; l < LANES; l = l + 1) begin
            checks = checks + 1;
            if (r_data[l*W +: W] !== src(((l < 4) ? 10 + l : 40 + l))) begin
                errors = errors + 1;
                $display("  PINGPONG lane %0d got %0d want %0d", l, r_data[l*W +: W],
                         src((l < 4) ? 10 + l : 40 + l));
            end
        end
        $display("ping pong: front %0d untouched while the back filled", front);

        $display("BANK_BUF checks %0d errors %0d", checks, errors);
        if (errors == 0) $display("BANK_BUF DONE");
        else             $display("BANK_BUF FAILED");
        $finish;
    end
endmodule
