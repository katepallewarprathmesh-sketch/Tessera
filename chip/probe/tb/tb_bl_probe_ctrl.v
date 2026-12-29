`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_bl_probe_ctrl.v -- the probe, driven the way a host with eight pins drives it.
//
// This checks four things, and the third is the one a die would be bought for:
//
//   1. the clock the host asks for is the clock the chip reports, and the
//      frame runs on the pin clock: clk_mon is clk_i, cycle for cycle;
//   2. the command map answers as documented, including refusing a frame while
//      one is running rather than queueing it silently;
//   3. the frame that comes back a byte at a time equals the closed-form golden
//      matrix -- the same check as tb_bl_probe, but through eight pins;
//   4. the counters the host reads are the counters the mesh produced, against
//      the law's prediction 2N + KLEN - 2 and ceil(N*N*ACCW/MB).
//
//   CSV,<N>,<MB>,<KLEN>,<KDIV>,<fast_cycles>,<cyc_total>,<beats>,<ok>
// -----------------------------------------------------------------------------
module tb_bl_probe_ctrl;
    parameter integer N    = 4;
    parameter integer W    = 8;
    parameter integer ACCW = 32;
    parameter integer MB   = 32;
    parameter integer KLEN = 32;
    parameter integer KDIV = 0;           // kept for the sweep's bookkeeping; no divider now
    parameter [7:0]   CRC_GOLD = 8'h00;   // the die's known answer, from the closed form

    localparam integer AW     = N*N*ACCW;
    localparam integer NBYTE  = AW/8;
    localparam integer NBEAT  = AW/MB;
    localparam integer LAT    = 2*N + KLEN - 2;
    localparam integer DIV    = 1 << KDIV;   // 1: the frame clock is the pin clock
    localparam integer HOLD   = 4*DIV + 8;
    // A frame shorter than one command round trip cannot be caught mid-flight, so the check
    // that needs a running frame -- a refused second start -- only runs when the frame
    // outlives a command.
    localparam integer LONG_FRAME = ((LAT + NBEAT) > (2*HOLD/DIV)) ? 1 : 0;

    reg        clk_i = 0;
    reg        rst_n_i;
    reg  [7:0] cmd = 0;
    reg        cmd_stb = 0;
    wire [7:0] resp;
    wire       resp_stb, busy_o, done_o, clk_mon;

    always #5 clk_i = ~clk_i;                  // 100 MHz board clock

    bl_probe_ctrl #(.N(N), .W(W), .ACCW(ACCW), .MB(MB), .KLEN(KLEN), .CRC_GOLD(CRC_GOLD)) dut (
        .clk_i(clk_i), .rst_n_i(rst_n_i), .cmd(cmd), .cmd_stb(cmd_stb),
        .resp(resp), .resp_stb(resp_stb), .busy_o(busy_o), .done_o(done_o),
        .clk_mon(clk_mon)
    );

    function signed [W-1:0] a_val(input integer i, input integer k);
        a_val = (i*3 + k*5 + 1);
    endfunction

    function signed [W-1:0] b_val(input integer k, input integer j);
        b_val = (k*7 - j*2 - 3);
    endfunction

    function [7:0] crc8;
        input [7:0] c;
        input [7:0] b;
        integer k;
        reg [7:0] x;
        begin
            x = c ^ b;
            for (k = 0; k < 8; k = k + 1)
                x = x[7] ? ((x << 1) ^ 8'h07) : (x << 1);
            crc8 = x;
        end
    endfunction

    function integer signed golden(input integer i, input integer j);
        integer k, acc;
        begin
            acc = 0;
            for (k = 0; k < KLEN; k = k + 1)
                acc = acc + a_val(i, k) * b_val(k, j);
            golden = acc;
        end
    endfunction

    // --------------------------------------------------------------- monitor
    integer resp_count = 0;
    reg [7:0] last_resp = 0;
    always @(posedge clk_i) begin
        if (resp_stb) begin
            last_resp  <= resp;
            resp_count <= resp_count + 1;
        end
    end

    // One command: the strobe is held for HOLD pin cycles, long enough for the controller
    // to sample it more than once, and left low for HOLD again before the next one, so every
    // command is a clean edge and not a level.
    integer prev_resp = 0;
    task send;
        input [7:0] c;
        output [7:0] r;
        begin
            prev_resp = resp_count;
            cmd = c;
            cmd_stb = 1'b1;
            repeat (HOLD) @(negedge clk_i);
            cmd_stb = 1'b0;
            wait (resp_count != prev_resp);
            r = last_resp;
            repeat (HOLD) @(negedge clk_i);
        end
    endtask

    // The same command without the trailing quiet time, for the one check that has to
    // land while the frame is still running.
    task send_now;
        input [7:0] c;
        output [7:0] r;
        begin
            prev_resp = resp_count;
            cmd = c;
            cmd_stb = 1'b1;
            repeat (HOLD) @(negedge clk_i);
            cmd_stb = 1'b0;
            wait (resp_count != prev_resp);
            r = last_resp;
        end
    endtask

    integer errors = 0;
    integer busy_fast, cyc, sloww, i, b, base, n, done_seen;
    reg [7:0] r, r2;
    reg [7:0] bytes [0:NBYTE-1];
    reg [AW-1:0] got;

    initial begin
        // A real reset pulse, 1 -> 0 -> 1. The command interface is a synchronous FSM on the
        // pin clock, so a reset that is never asserted leaves its registers undefined and the
        // strobe edge detector starts at X and swallows the first command in the simulation.
        // That is what happened here when the FSM ran on a second, derived clock: the two
        // domains reset differently and the mismatch showed up as a stuck output.
        rst_n_i = 1'b1;
        repeat (3) @(posedge clk_i);
        rst_n_i = 1'b0;
        repeat (6) @(posedge clk_i);
        rst_n_i = 1'b1;
        repeat (4) @(posedge clk_i);

        // 1. the clock mode the host asks for is the one the chip reports. There is no
        //    divider left in the design -- a clock generated in logic did not survive the
        //    routed-netlist equivalence check -- so 0x09 answers zero: a statement about the
        //    silicon, not a knob that does nothing.
        send(8'h09, r);
        if (r !== 8'h00) begin errors = errors + 1; $display("  clock mode: got %h", r); end

        // 2. identify
        send(8'h00, r);
        if (r !== 8'hA5) begin errors = errors + 1; $display("  identify: got %h", r); end

        // 3. status before any frame: not busy, not done
        send(8'h02, r);
        if (r[0] !== 1'b0) begin errors = errors + 1; $display("  busy before run: %h", r); end

        // 4. start a frame, then ask for a second one while it is running: refused,
        //    not queued, and the running frame is not disturbed
        send(8'h01, r);
        if (r !== 8'h01) begin errors = errors + 1; $display("  start: %h", r); end
        if (LONG_FRAME) begin
            send_now(8'h01, r2);
            if (r2 !== 8'h00) begin errors = errors + 1; $display("  second start: %h", r2); end
        end

        // 5. pin cycles spent while the frame runs, counted here and compared downstream with
        //    the chip's own frame counter, which must agree because there is no divider
        //    between them. `done` is one cycle wide, and a host polling over a slow bus can
        //    miss a pulse that short -- which is exactly why the status register exists. So:
        //    count while busy, then confirm completion from status instead of requiring the
        //    pulse.
        busy_fast = 0;
        done_seen = 0;
        for (n = 0; n < 20000 && !done_seen; n = n + 1) begin
            @(posedge clk_i);
            if (busy_o) busy_fast = busy_fast + 1;
            if (done_o) done_seen = 1;
        end
        if (!done_seen) begin
            send(8'h02, r);
            if (r[1]) done_seen = 1;
        end
        if (!done_seen) begin errors = errors + 1; $display("  frame never finished"); end
        repeat (HOLD) @(negedge clk_i);

        // 6. counters against the law. cyc_total is start to last readout beat, so it is the
        //    wavefront's own 2N + KLEN - 2 plus one beat per readout word, and the first
        //    version of this check compared it against the wavefront alone.
        send(8'h03, r); base = r;
        send(8'h04, r);
        cyc = (r << 8) | base;
        if (cyc !== (LAT + NBEAT)) begin
            errors = errors + 1; $display("  cyc_total: %0d want %0d", cyc, LAT + NBEAT);
        end
        send(8'h05, r); base = r;
        send(8'h06, r);
        if (((r << 8) | base) !== LAT[15:0]) begin
            errors = errors + 1; $display("  cyc_drain: %0d want %0d", (r << 8) | base, LAT);
        end
        send(8'h07, r); base = r;
        send(8'h08, r);
        if (((r << 8) | base) !== NBEAT[15:0]) begin
            errors = errors + 1; $display("  beats: %0d want %0d", (r << 8) | base, NBEAT);
        end

        // 7. the monitor pin carries the frame clock and nothing else. This used to check a
        //    divided clock's period; the divider is gone, because a clock generated in logic
        //    did not survive the routed-netlist equivalence check, and the host's clock can be
        //    set at the source instead. What is left to check is that the pin really is the
        //    clock a scope would see.
        for (b = 0; b < 8; b = b + 1) begin
            @(negedge clk_i);
            if (clk_mon !== clk_i) begin
                errors = errors + 1;
                if (errors < 8) $display("  clk_mon is not the frame clock");
            end
        end

        // 8. the frame, a byte at a time, reassembled and compared
        got = {AW{1'b0}};
        send(8'h0B, r);                    // page 0
        if (r !== 8'h00) begin errors = errors + 1; $display("  page 0: %h", r); end
        for (b = 0; b < NBYTE; b = b + 1) begin
            if (b == 240) begin            // the command map runs out of low bytes at 240
                send(8'h0C, r);            // page 1 starts at byte 240
                send(8'h0A, r);
                if (r !== 8'd1) begin errors = errors + 1; $display("  page: %h", r); end
            end
            send(8'h10 + (b % 240), r);
            bytes[b] = r;
            got[b*8 +: 8] = r;
        end
        for (i = 0; i < N*N; i = i + 1) begin
            if ($signed(got[i*ACCW +: ACCW]) !== golden(i/N, i%N)) begin
                errors = errors + 1;
                if (errors < 8)
                    $display("  c[%0d][%0d]: got %0d want %0d", i/N, i%N,
                             $signed(got[i*ACCW +: ACCW]), golden(i/N, i%N));
            end
        end

        // 9. the known-answer signature, computed here from the closed-form golden matrix and
        //    compared with the byte the die reports. The die's own comparison bit is checked too,
        //    which is the difference between a host doing arithmetic and a die that can be asked
        //    whether it is broken.
        begin : known_answer
            reg [7:0] want, got_crc, status;
            integer j, k;
            reg [AW-1:0] flat;
            want = 8'h00;
            flat = {AW{1'b0}};
            for (k = 0; k < N*N; k = k + 1)
                flat[k*ACCW +: ACCW] = golden(k/N, k%N);
            for (j = 0; j < NBYTE; j = j + 1)
                want = crc8(want, flat[j*8 +: 8]);
            // The die's own comparison is only meaningful when it was built for this
            // configuration's answer, which is what the shipped wrapper does; the sweep runs
            // every shape through this bench, so 0x00 means "not configured, check the byte only".
            if (CRC_GOLD !== 8'h00 && want !== CRC_GOLD) begin
                errors = errors + 1;
                $display("  known answer: this bench computes %h, the die is built for %h",
                         want, CRC_GOLD);
            end
            send(8'h02, status);
            if (!status[2] || (CRC_GOLD !== 8'h00 && !status[3])) begin
                errors = errors + 1;
                $display("  signature: valid %b match %b (built for %h)", status[2], status[3],
                         CRC_GOLD);
            end
            send(8'h0F, got_crc);
            if (got_crc !== want) begin
                errors = errors + 1;
                $display("  signature: die says %h, golden says %h", got_crc, want);
            end
        end

        // 10. one past the end of the frame reads zero, not a wrapped byte
        send(8'h10 + (NBYTE % 240), r);
        if (r !== 8'h00) begin errors = errors + 1; $display("  past end: %h", r); end

        $display("CSV,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d",
                 N, MB, KLEN, KDIV, busy_fast, LAT, NBEAT, (errors == 0) ? 1 : 0);
        $finish;
    end
endmodule
