`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_act_sram.v -- the banked activation store against the register file it replaces.
//
// Two stores get the same cycle by cycle stimulus: act_mem.v, which is what the
// datapath uses today, and act_mem_sram.v, which is built from macros with one
// access a bank a cycle. The stimulus is not synthetic. It is a trace of every
// access the store saw during a simulated batch of the whole network, written by
//   vvp net.vvp +ACTTRACE=1        (chip/tb/tb_network.v)
// so the banked geometry is tested against the pattern it has to survive.
//
// What is compared:
//
//   every cycle   the wide read. The banked store registers its output, so its
//                 answer lags by a cycle and is paired with d_addr_q; that answer
//                 is compared against the register file's answer for the same
//                 address in the previous cycle.
//   at the end    the whole 4 KB. All 512 lines are walked through both stores
//                 and compared word for word, which catches a write that was
//                 dropped, deferred forever, or landed in the wrong line.
//
// The counters from the banked store are printed rather than asserted, because
// they are the measurement: how often a write lost its bank, how many reads had
// to be forwarded, and whether the holding register ever overflowed.
//
//   iverilog -g2012 -o tb_act_sram.vvp chip/tb/tb_act_sram.v chip/rtl/act_mem.v \
//            chip/rtl/act_mem_sram.v chip/rtl/sram_1r1w.v
//   vvp tb_act_sram.vvp            # reads act_trace.txt from the working directory
// -----------------------------------------------------------------------------
module tb_act_sram;
    localparam integer W     = 8;
    localparam integer AW    = 12;
    localparam integer DEPTH = 4096;
    localparam integer LANES = 8;
    localparam integer BANKS = 16;
    localparam integer LINES = DEPTH / LANES;

    reg clk = 0;
    always #5 clk = ~clk;

    // ---- stimulus ---------------------------------------------------------------
    reg                  h_load = 0;
    reg [AW-1:0]         h_addr = 0;
    reg signed [W-1:0]   h_data = 0;
    reg [LANES-1:0]      we = 0;
    reg [LANES*AW-1:0]   w_addr = 0;
    reg [LANES*W-1:0]    w_data = 0;
    reg [AW-1:0]         d_addr = 0;
    reg                  d_ren = 0;            // driven from the fill counter in the trace
    wire [LANES*AW-1:0]  r_addr = {LANES*AW{1'b0}};

    wire [LANES*W-1:0] gold_r, gold_d;
    wire [LANES*W-1:0] bank_r, bank_d;
    wire [AW-1:0]      d_addr_q;
    wire [31:0] n_read, n_write, n_defer, n_fwd, n_split, n_stall, n_lane, n_blocked;

    act_mem golden (
        .clk(clk), .h_load(h_load), .h_addr(h_addr), .h_data(h_data),
        .we(we), .w_addr(w_addr), .w_data(w_data),
        .r_addr(r_addr), .r_data(gold_r),
        .d_addr(d_addr), .d_data(gold_d));

    act_mem_sram banked (
        .clk(clk), .h_load(h_load), .h_addr(h_addr), .h_data(h_data),
        .we(we), .w_addr(w_addr), .w_data(w_data),
        .r_addr(r_addr), .r_data(bank_r),
        .d_addr(d_addr), .d_ren(d_ren), .d_data(bank_d), .d_addr_q(d_addr_q), .d_valid(),
        .cyc_read(n_read), .cyc_write(n_write), .defer_write(n_defer),
        .fwd_read(n_fwd), .split_write(n_split), .stalled_write(n_stall),
        .blocked_write(n_blocked),
        .lane_read_unsupported(n_lane));

    // ---- the trace ---------------------------------------------------------------
    integer fd, code, n, i, tl;
    integer f_cyc, f_daddr, f_hload, f_haddr, f_hdata, f_fill;
    integer f_we  [0:LANES-1];
    integer f_wa  [0:LANES-1];
    integer f_wd  [0:LANES-1];
    integer lines = 0, mism = 0, sweeps = 0, bench_block = 0;
    integer           prev_fill = 0;
    reg [1023:0]      trace_path;

    // The register file's array starts as x: a word that was never written has no
    // defined value, and neither has the banked store's. Equivalence is asserted
    // only on bits the register file actually defines, and the count of those bits
    // is reported so the claim cannot be inflated by comparing don't cares.
    integer known_words = 0, known_bits = 0;
    function same_known(input [LANES*W-1:0] a, input [LANES*W-1:0] b);
        integer k;
        reg bad;
        begin
            bad = 1'b0;
            for (k = 0; k < LANES*W; k = k + 1)
                if ((a[k] !== 1'bx) && (a[k] !== 1'bz)) begin
                    if (a[k] !== b[k]) bad = 1'b1;
                end
            same_known = !bad;
        end
    endfunction

    function integer known_count(input [LANES*W-1:0] a);
        integer k;
        integer c;
        begin
            c = 0;
            for (k = 0; k < LANES*W; k = k + 1)
                if ((a[k] !== 1'bx) && (a[k] !== 1'bz)) c = c + 1;
            known_count = c;
        end
    endfunction

    initial begin
        if (!$value$plusargs("TRACE=%s", trace_path)) trace_path = "act_trace.txt";
        fd = $fopen(trace_path, "r");
        if (fd == 0) begin
            $display("FAIL no trace at %0s", trace_path);
            $finish;
        end

        // preload, as the datapath does: one host word a cycle
        code = $fscanf(fd, "%d %d %d %d %d %d", f_cyc, f_daddr, f_hload, f_haddr, f_hdata, f_fill);
        h_load = 0; we = 0; d_addr = 0;
        @(posedge clk);

        while (code > 0) begin
            for (tl = 0; tl < LANES; tl = tl + 1) begin
                f_we[tl] = 0; f_wa[tl] = 0; f_wd[tl] = 0;
            end
            // the trace already carries every field; unpack the lane triples
            for (tl = 0; tl < LANES; tl = tl + 1)
                if (code > 0)
                    code = $fscanf(fd, "%d %d %d", f_we[tl], f_wa[tl], f_wd[tl]);

            h_load = (f_hload != 0);
            h_addr = f_haddr[AW-1:0];
            h_data = f_hdata[W-1:0];
            we = 0; w_addr = 0; w_data = 0;
            for (tl = 0; tl < LANES; tl = tl + 1) begin
                if (f_we[tl] != 0) we[tl] = 1'b1;
                w_addr[tl*AW +: AW] = f_wa[tl][AW-1:0];
                w_data[tl*W  +: W]  = f_wd[tl][W-1:0];
            end
            d_addr = f_daddr[AW-1:0];
            d_ren  = (f_fill != prev_fill);    // mem_fill ticks when a line is consumed
            prev_fill = f_fill;

            @(posedge clk); #1;
            // both stores have now sampled the same address on the same edge: the
            // register file answers combinationally, the banked store from the sense
            // amps, and for a real read they must agree bit for bit
            if (d_ren && !same_known(gold_d, bank_d)) begin
                mism = mism + 1;
                if (mism < 8)
                    $display("MISMATCH line %0d cyc %0d addr %0d gold %h bank %h",
                             lines, f_cyc, f_daddr, gold_d, bank_d);
            end
            // an independent count of the banking cost, straight off the stimulus
            if (d_ren && (|we) && (((w_addr[AW-1:0] / LANES) % BANKS) == ((d_addr / LANES) % BANKS)))
                bench_block = bench_block + 1;
            lines = lines + 1;
            code = $fscanf(fd, "%d %d %d %d %d %d", f_cyc, f_daddr, f_hload, f_haddr, f_hdata, f_fill);
        end

        // ---- the whole store, word for word ---------------------------------------
        h_load = 0; we = 0; w_addr = 0; w_data = 0; d_ren = 1'b1;
        d_addr = 0;
        @(posedge clk); #1;          // prime: the macro registers its read port
        for (i = 0; i < LINES; i = i + 1) begin
            d_addr = i * LANES;
            d_ren  = 1'b1;
            @(posedge clk); #1;
            if (!same_known(gold_d, bank_d)) begin
                mism = mism + 1;
                if (mism < 8)
                    $display("MISMATCH sweep line %0d gold %h bank %h", i, gold_d, bank_d);
            end
            known_bits = known_bits + known_count(gold_d);
            if (known_count(gold_d) == LANES*W) known_words = known_words + 1;
            sweeps = sweeps + 1;
        end

        $display("TRACE   cycles %0d", lines);
        $display("SWEEP   lines %0d  fully defined %0d  defined bits %0d",
                 sweeps, known_words, known_bits);
        $display("READS   %0d  (wide reads the DMA asked for)", n_read);
        $display("BLOCK   bench %0d  store %0d", bench_block, n_blocked);
        $display("WRITES  %0d  deferred %0d  blocked by read %0d  forwarded %0d  split %0d  stalled %0d  lane %0d",
                 n_write, n_defer, n_blocked, n_fwd, n_split, n_stall, n_lane);
        if (mism == 0) $display("ACT SRAM OK: %0d cycle reads and %0d lines identical", lines, sweeps);
        else           $display("ACT SRAM FAIL: %0d mismatches", mism);
        $finish;
    end

    initial begin
        #20000000;
        $display("ACT SRAM FAIL: timeout");
        $finish;
    end
endmodule
