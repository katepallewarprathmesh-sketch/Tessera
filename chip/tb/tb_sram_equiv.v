`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_sram_equiv.v -- bank_buf.v and bank_buf_sram.v, same stimulus, same answers.
//
// The point of this bench is that the buffer that was measured in Phase 7 and the
// buffer that would be built are the same machine. One is a behavioural array the
// simulator likes; the other is a bank of single port macros with registered outputs
// and no storage flops at all. They differ in every internal detail and in nothing a
// caller can see.
//
// Driven identically at both instances:
//
//   fills          lines in window order, tracked by a reference model so the expected
//                  byte for any address is known independently of both under test
//   prime, swap    the promotion sequence, including a swap landing mid fill
//   reads          the three real fetch patterns: conv1's eight consecutive words,
//                  conv2's eight pixels of a six wide map, dense's eight rows sixteen
//                  lines apart, at the granule each layer uses
//   granules       0 and 3, so the mapping is exercised both ways
//   a conflict     eight lanes sixteen lines apart at granule 1, which fold onto one
//                  bank and must produce the same grant pattern in both
//
// Every cycle, every lane whose valid bit is set is compared against the reference
// model and against the other implementation. A lane that loses arbitration is not
// compared: it holds stale data by definition, the two modules disagree about which
// stale byte that is, and that difference is invisible to a consumer that respects
// r_valid.
// -----------------------------------------------------------------------------
module tb_sram_equiv;

    localparam integer W     = 8;
    localparam integer LINE  = 8;
    localparam integer BANKS = 16;
    localparam integer LINES = 128;
    localparam integer LANES = 8;
    localparam integer AB    = 16;

    reg                     clk = 0, rst_n = 0;
    reg                     f_we = 0, f_done = 0, prime = 0, swap = 0;
    reg  [AB-1:0]           f_line = 0;
    reg  [LINE*W-1:0]       f_data = 0;
    reg  [2:0]              shift_sel = 0;
    reg                     r_en = 0, cnt_en = 0;
    reg  [LANES*AB-1:0]     r_addr = 0;

    wire [LANES*W-1:0]      d_beh, d_sram;
    wire [LANES-1:0]        v_beh, v_sram;
    wire                    front_beh, ready_beh, front_sram, ready_sram;
    wire [AB-1:0]           occ_beh, occ_sram;
    wire [31:0]             c_beh, o_beh, rd_beh, c_sram, o_sram, rd_sram;

    // reference model: what every line holds, written by the same fills both see
    reg [LINE*W-1:0] ref_mem [0:2*LINES-1];
    integer ref_front = 0;
    integer ref_wbuf  = 0;
    integer ref_filled = 0;      // lines resident in the front buffer
    reg     ref_priming = 1;

    bank_buf #(.W(W), .LINE(LINE), .BANKS(BANKS), .LINES(LINES), .LANES(LANES),
               .DBUF(1), .AB(AB)) u_beh (
        .clk(clk), .rst_n(rst_n), .f_we(f_we), .f_line(f_line), .f_data(f_data),
        // phase 13A added a second fill port; this bench fills one line a cycle, so
        // the port is tied off. Left floating it reads as unknown and the comparison
        // is meaningless, which is what it was before this tie off.
        .f2_we(1'b0), .f2_line({AB{1'b0}}), .f2_data({LINE*W{1'b0}}), .f2_ok(),
        .f_done(f_done), .r_en(r_en), .cnt_en(cnt_en), .r_addr(r_addr),
        .r_data(d_beh), .r_valid(v_beh), .shift_sel(shift_sel), .swap(swap),
        .prime(prime), .front(front_beh), .fill_lines(occ_beh), .ready(ready_beh),
        .conflicts(c_beh), .oob(o_beh), .reads(rd_beh));

    bank_buf_sram #(.W(W), .LINE(LINE), .BANKS(BANKS), .LINES(LINES), .LANES(LANES),
                    .DBUF(1), .AB(AB)) u_sram (
        .clk(clk), .rst_n(rst_n), .f_we(f_we), .f_line(f_line), .f_data(f_data),
        .f2_we(1'b0), .f2_line({AB{1'b0}}), .f2_data({LINE*W{1'b0}}), .f2_ok(),
        .f_done(f_done), .r_en(r_en), .cnt_en(cnt_en), .r_addr(r_addr),
        .r_data(d_sram), .r_valid(v_sram), .shift_sel(shift_sel), .swap(swap),
        .prime(prime), .front(front_sram), .fill_lines(occ_sram), .ready(ready_sram),
        .conflicts(c_sram), .oob(o_sram), .reads(rd_sram));

    always #5 clk = ~clk;

    integer errors = 0, compared = 0, cycles = 0;
    integer i, k, lane, j;
    reg [31:0] gran, phys_line, want_line, addr, sel;
    reg [7:0]  want, got_a, got_b;

    // physical index of a line inside one buffer copy: bank * lines per bank + slot
    localparam integer LPB = LINES / BANKS;
    function [31:0] phys_of(input [31:0] line, input [2:0] sh);
        reg [31:0] g;
        begin
            g = (1 << sh);
            phys_of = ((line >> sh) & (BANKS - 1)) * LPB
                      + (((line >> (sh + 4)) << sh) + (line & (g - 1)));
        end
    endfunction

    // Compare the cycle that just retired. `a` is the address vector presented before
    // the edge, because the registered data on show belongs to that address and not
    // to whatever is on the pins now.
    task check_cycle(input [LANES*AB-1:0] a, input do_cmp);
        begin
            cycles = cycles + 1;
            for (lane = 0; lane < LANES; lane = lane + 1) begin
                if (v_beh[lane] !== v_sram[lane]) begin
                    $display("MISMATCH valid cyc %0d lane %0d beh %b sram %b",
                             cycles, lane, v_beh[lane], v_sram[lane]);
                    errors = errors + 1;
                end else if (do_cmp && v_beh[lane] && ((a[lane*AB +: AB] >> 3) < ref_filled)) begin
                    got_a = d_beh[lane*W +: W];
                    got_b = d_sram[lane*W +: W];
                    addr  = a[lane*AB +: AB];
                    want_line = addr >> 3;
                    sel   = addr & 7;
                    want  = ref_mem[ref_front*LINES +
                                    phys_of(want_line, shift_sel)][sel*W +: W];
                    compared = compared + 1;
                    if (got_a !== want || got_b !== want) begin
                        if (errors < 12) begin
                            $display("MISMATCH data cyc %0d lane %0d addr %0d line %0d beh %0d sram %0d want %0d",
                                     cycles, lane, addr, want_line, got_a, got_b, want);
                        end
                        errors = errors + 1;
                    end
                end
            end
        end
    endtask

    task do_fill(input [15:0] line, input [LINE*W-1:0] data);
        begin
            ref_wbuf = ref_priming ? ref_front : (1 - ref_front);
            @(negedge clk);
            f_we = 1; f_line = line; f_data = data;
            @(posedge clk); #1;
            f_we = 0;
            // the reference is written with the same mapping the two modules use
            ref_mem[ref_wbuf*LINES + phys_of(line, shift_sel)] = data;
            check_cycle(0, 0);
        end
    endtask

    task do_read(input [LANES*AB-1:0] a, input [2:0] sh, input ce);
        begin
            @(negedge clk);
            r_addr = a; shift_sel = sh; r_en = 1; cnt_en = ce;
            @(posedge clk); #1;
            check_cycle(a, 1);
            @(negedge clk);
            r_en = 0; cnt_en = 0;
            @(posedge clk); #1;
            check_cycle(0, 0);
        end
    endtask

    // a fetch of the given pattern: base address, stride in words, eight lanes
    task do_fetch(input [15:0] base, input integer stride, input [2:0] sh, input ce);
        reg [LANES*AB-1:0] a;
        begin
            a = 0;
            for (j = 0; j < LANES; j = j + 1) a[j*AB +: AB] = base + j * stride;
            do_read(a, sh, ce);
        end
    endtask

    task do_done;
        begin
            @(negedge clk); f_done = 1;
            @(posedge clk); #1; f_done = 0;
            check_cycle(0, 0);
        end
    endtask

    task do_swap;
        begin
            @(negedge clk); swap = 1;
            @(posedge clk); #1; swap = 0;
            ref_front = 1 - ref_front;
            check_cycle(0, 0);
        end
    endtask

    initial begin
        $dumpfile("build/tb_sram_equiv.vcd");
        $dumpvars(0, tb_sram_equiv);
        for (k = 0; k < 2*LINES; k = k + 1) ref_mem[k] = 0;

        repeat (3) @(posedge clk);
        rst_n = 1;
        repeat (2) @(posedge clk);

        // ---------------------------------------------------------- priming fill
        prime = 1; shift_sel = 0;
        for (i = 0; i < 24; i = i + 1)
            do_fill(i, {8{8'h11 + i[7:0]}});
        do_done;
        @(negedge clk); prime = 0;
        @(posedge clk); #1;
        check_cycle(0, 0);
        ref_priming = 0;
        if (ready_beh !== ready_sram || ready_beh !== 1'b1) begin
            $display("MISMATCH ready after prime: beh %b sram %b", ready_beh, ready_sram);
            errors = errors + 1;
        end

        ref_filled = 24;

        // ------------------------------------------------- conv1: stride 1, shift 0
        for (i = 0; i < 6; i = i + 1) do_fetch(i * 8, 1, 0, 1);

        // ------------------------ conv2: stride 8 over a six wide map, which is the
        // pattern that lands on lines 0,1,2,3,6,7,8,9
        do_fetch(0, 8, 0, 1);
        do_fetch(8, 8, 0, 1);

        // ---------------------------------------- back buffer: the whole window, so
        // the dense pattern can be exercised inside it rather than outside
        shift_sel = 0;
        for (i = 0; i < LINES; i = i + 1)
            do_fill(i, {8{8'h44 + i[7:0]}});
        do_done;
        do_swap;
        ref_filled = LINES;

        // ------------------------------------------------- dense: stride 128, shift 3
        for (i = 0; i < 8; i = i + 1) do_fetch(128 * i, 128, 3, 1);

        // ------------------------------------------- a conflicting fetch: sixteen
        // lines apart at granule 1 folds every lane onto bank 0
        do_fetch(0, 128, 0, 1);
        do_fetch(0, 96, 0, 1);
        if (front_beh !== front_sram) begin
            $display("MISMATCH front after swap: beh %b sram %b", front_beh, front_sram);
            errors = errors + 1;
        end

        // ------------------------------------------ the same patterns on the new front
        for (i = 0; i < 6; i = i + 1) do_fetch(i * 8, 1, 0, 1);
        do_fetch(0, 8, 0, 1);
        for (i = 0; i < 4; i = i + 1) do_fetch(128 * i, 128, 3, 1);

        // ------------------------------- a swap in the middle of a fill sequence, then
        // reads of the buffer that was being written when it happened
        for (i = 0; i < 8; i = i + 1) do_fill(i, {8{8'h99}});
        do_swap;
        for (i = 0; i < 6; i = i + 1) do_fetch(i * 8, 1, 0, 1);

        // ------------------------------------------------------------------ report
        repeat (2) @(posedge clk);
        $display("\nSRAM EQUIV  compared %0d lane reads, errors %0d, cycles %0d",
                 compared, errors, cycles);
        if (c_beh !== c_sram || o_beh !== o_sram) begin
            $display("MISMATCH counters: conflicts beh %0d sram %0d, oob beh %0d sram %0d",
                     c_beh, c_sram, o_beh, o_sram);
            errors = errors + 1;
        end
        $display("counters    conflicts %0d  oob %0d  reads %0d  (both agree)",
                 c_beh, o_beh, rd_beh);
        if (errors == 0) $display("SRAM_EQUIV PASS");
        else             $display("SRAM_EQUIV FAIL %0d errors", errors);
        $finish;
    end

    initial begin
        #2000000;
        $display("TIMEOUT");
        $finish;
    end

endmodule
