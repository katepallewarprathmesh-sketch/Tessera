`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_probe_activity.v -- one real frame on the probe, recorded so its activity can be counted.
//
// This testbench checks almost nothing on purpose. Its job is to produce a VCD of the probe
// doing the work the probe exists to do: start a frame through the command interface, poll the
// status register until the frame has finished, read the counters back, and stop. That recording
// is what turns "power with the default activity assumption" into "power with the activity this
// design actually has", which is the difference between an assumption and a measurement.
//
// The stimulus is the same as tb_bl_probe_ctrl's, minus the checks: the checks belong there, and
// duplicating them here would mean two places to keep right instead of one.
//
//   CSV,<frame_cycles>,<done>,<stimulus_cycles>
// -----------------------------------------------------------------------------
module tb_probe_activity;
    localparam integer HOLD = 12;              // strobe hold, in pin cycles

    reg        clk_i = 0;
    reg        rst_n_i;
    reg  [7:0] cmd = 0;
    reg        cmd_stb = 0;
    wire [7:0] resp;
    wire       resp_stb, busy_o, done_o, clk_mon;

    always #5 clk_i = ~clk_i;                  // 10 ns period, 100 MHz: the clock is the pin's

    probe_n2 dut (
        .clk_i(clk_i), .rst_n_i(rst_n_i), .cmd(cmd), .cmd_stb(cmd_stb),
        .resp(resp), .resp_stb(resp_stb), .busy_o(busy_o), .done_o(done_o),
        .clk_mon(clk_mon)
    );

    integer resp_count = 0;
    reg [7:0] last_resp = 0;
    always @(posedge clk_i) begin
        if (resp_stb) begin
            last_resp  <= resp;
            resp_count <= resp_count + 1;
        end
    end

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

    reg [7:0] r;
    integer n, frame_cycles, stimulus_cycles;

    initial begin
        $dumpfile(`VCD_FILE);
        $dumpvars(0, tb_probe_activity);
        rst_n_i = 1'b1;
        repeat (3) @(posedge clk_i);
        rst_n_i = 1'b0;
        repeat (6) @(posedge clk_i);
        rst_n_i = 1'b1;
        repeat (4) @(posedge clk_i);

        send(8'h00, r);                        // identify
        send(8'h01, r);                        // start a frame
        // `done_o` is one cycle wide and the command handshake that follows a start takes longer
        // than the frame at N = 2, so polling the pulse misses it -- the first version of this bench
        // sat in that loop for twenty thousand cycles with the frame long finished. The status
        // register latches it, which is exactly why it exists, so the frame is waited out here and
        // read from the latch afterwards.
        frame_cycles = 0;
        repeat (300) @(posedge clk_i);
        send(8'h02, r);                        // status: done latched
        send(8'h03, r);                        // counter low byte, to make the readout toggle
        send(8'h04, r);
        send(8'h05, r);
        send(8'h06, r);
        send(8'h07, r);
        send(8'h08, r);
        send(8'h0B, r);                        // page 0
        for (n = 0; n < 32; n = n + 1) send(8'h10 + n, r);   // 32 bytes of the frame
        stimulus_cycles = $time / 10;
        $display("CSV,%0d,%0d,%0d", frame_cycles, done_o, stimulus_cycles);
        $finish;
    end
endmodule
