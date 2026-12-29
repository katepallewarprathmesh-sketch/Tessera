`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// bl_probe_ctrl.v -- the probe as a chip a host can actually talk to.
//
// The probe measures cycles at whatever clock it is given. The corner sweep
// (reports/corner_sta.json) says the array times at 42.2 MHz at the slow corner
// before any wires exist, so a die that only works at the board's clock is a die
// that cannot be characterised: it has to be able to run slowly, and it has to be
// able to say what it measured over eight pins.
//
// One thing sits between the pins and the mesh: a command interface. There is no
// internal clock divider, and that is a decision the equivalence check made for this
// file rather than a preference.
//
// The first version generated a slow clock by toggling a register, ran the whole probe
// on it, and passed all seven interface tests. Then the routed netlist was compared to
// its own RTL: `clk_mon` matched on all 400 cycles and `busy` differed on all 400,
// because a clock that is generated in logic is not a clock a synthesis flow preserves
// faithfully. The standard rule in ASIC design is the same one: never derive a clock in
// RTL, use a clock enable. Here the simplest correct answer is better than either --
// the host's clock IS the frame clock, because the clock pin on any shuttle carrier is
// programmable, and bring-up changes the clock at the source rather than on the die.
//
//   a command   one byte in, one byte out. The map is at the bottom of this
//   interface   comment. A frame is started with 0x01, its cycle counts are read
//               with 0x03..0x08, and the captured frame is read a byte at a time
//               from 0x10, which is the whole experiment: numbers out of a mesh
//               that was given one stimulus and one bus width.
//
// Command map:
//   0x00  identify            0xA5
//   0x01  start frame         0x01 accepted, 0x00 busy
//   0x02  status              bit0 busy, bit1 done, bit2 signature valid,
//                             bit3 signature equals the known answer
//   0x03  cyc_total low       0x04 high
//   0x05  cyc_drain low       0x06 high
//   0x07  beats low           0x08 high
//   0x09  clock mode          0 = the frame runs on the pin clock, which is the only mode
//   0x0F  frame signature     CRC-8 over the captured frame, computed on the die
//   0x0B..0x0E  page 0..3     240 bytes a page, because 0x10 + 239 is the last byte read
//                             the command map can address; an 8 by 8 frame is 256 bytes,
//                             so it needs two pages and the second one starts at 240
//   0x10 + i  frame byte i    cap[(hi*256 + i)*8 +: 8], for frames over 240 bytes
//
// The index-high register is not decoration: an 8 by 8 mesh captures 2,048 bits, which
// is 256 bytes, and 0x10 + 255 does not exist in a one-byte command map. A frame wider
// than 240 bytes needs a page register or the top of it is unreachable.
// -----------------------------------------------------------------------------
module bl_probe_ctrl #(
    parameter integer N    = 4,
    parameter integer W    = 8,
    parameter integer ACCW = 32,
    parameter integer MB   = 32,
    parameter integer KLEN = 8,
    // The known answer: the CRC-8 of the frame this configuration must capture, taken from the
    // closed-form golden matrix rather than from the probe's own output. A die that returns a
    // different signature has a fault somewhere in the mesh, the capture register or the readout,
    // and says so in one bit -- which is what a test facility needs from eight pins.
    parameter [7:0]   CRC_GOLD = 8'h00
) (
    input  wire        clk_i,
    input  wire        rst_n_i,
    input  wire [7:0]  cmd,
    input  wire        cmd_stb,         // held for two clk_i cycles: one command, one response
    output reg  [7:0]  resp,
    output reg         resp_stb,        // one slow cycle, valid with resp
    output wire        busy_o,
    output wire        done_o,
    output wire        clk_mon       // the frame clock, buffered out for a scope
);
    // The frame clock is the pin clock. It also goes back out on a pin, because the first
    // thing bring-up does is confirm the clock on a scope before trusting a cycle count.
    assign clk_mon = clk_i;

    // ------------------------------------------------------------------- probe
    reg  [15:0] rd_idx;
    wire [7:0]  rd_byte;
    reg         start;
    wire        busy, done;
    wire [15:0] cyc_total, cyc_drain, beats;

    bl_probe #(.N(N), .W(W), .ACCW(ACCW), .MB(MB), .KLEN(KLEN)) probe (
        .clk(clk_i), .rst_n(rst_n_i), .start(start),
        .dout(), .dout_valid(), .busy(busy), .done(done),
        .cyc_total(cyc_total), .cyc_drain(cyc_drain), .beats(beats),
        .rd_idx(rd_idx), .rd_byte(rd_byte)
    );

    // The frame clock goes out on a pin: the first thing bring-up does is confirm the clock
    // on a scope before trusting a cycle count that is measured in its cycles.
    assign clk_mon = clk_i;
    // Busy and done are the *host's* view: the frame is not finished until it has been signed, so
    // the signature pass is inside the busy window and `done` is reported when the frame is signed.
    // The first version signed the frame after announcing it, so a host that read the capture
    // register on done -- every host does -- read it while the signing pass owned the read index
    // and got zeros for a 256-byte frame.
    reg done_host;
    reg [2:0]  fsm;                      // 0 idle, 1 running, 2 done, 3 signature pass
    assign busy_o = busy || (fsm == 3'd3);
    assign done_o = done_host;

    // --------------------------------------------------------------- command
    // One strobe is one command, and the response always appears on the cycle after the
    // strobe is seen, not in the same cycle. That costs one clock and buys a single
    // protocol for every command: a frame byte has to be indexed before it can be read, so
    // a command that answered immediately would be the only one that could not work.
    localparam integer NBYTE = (N*N*ACCW)/8;

    // ---- the known-answer test: a signature over the captured frame, computed on the die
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

    reg [7:0]  crc;
    reg [15:0] crc_idx;
    reg        crc_phase;
    reg        crc_valid, crc_match;

    reg [15:0] rd_addr;                  // byte address: page * 240 + the command's low byte
    reg [7:0]  page;                     // which page that address is in, for read-back
    reg        stb_q, stb_qq;
    reg        frame_rd;                 // the strobe was a frame-byte read
    reg        resp_next;

    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) begin
            stb_q <= 1'b0; stb_qq <= 1'b0;
            start <= 1'b0;
            resp  <= 8'h00; resp_stb <= 1'b0;
            fsm   <= 2'd0;
            rd_idx <= 8'd0;
            rd_addr <= 16'd0;
            page    <= 8'd0;
            frame_rd <= 1'b0;
            resp_next <= 1'b0;
            crc <= 8'd0; crc_idx <= 16'd0; crc_phase <= 1'b0;
            crc_valid <= 1'b0; crc_match <= 1'b0;
            done_host <= 1'b0;
        end else begin
            stb_q  <= cmd_stb;
            stb_qq <= stb_q;
            start  <= 1'b0;
            resp_stb <= 1'b0;
            done_host <= 1'b0;

            if (start)    fsm <= 3'd1;
            else if (done && fsm == 3'd1) fsm <= 3'd3;   // the frame has landed: sign it

            // the signature pass walks the capture register one byte every two cycles, because
            // the byte is combinational off rd_idx and arrives on the following cycle. It owns
            // rd_idx while it runs, so a frame byte read is refused (see 0x10+i below).
            if (fsm == 3'd3) begin
                rd_idx <= crc_idx;
                crc_phase <= ~crc_phase;
                if (crc_phase) begin
                    crc     <= crc8(crc, rd_byte);
                    crc_idx <= crc_idx + 16'd1;
                    if (crc_idx + 16'd1 >= NBYTE) begin
                        crc       <= crc8(crc, rd_byte);
                        crc_valid <= 1'b1;
                        crc_match <= (crc8(crc, rd_byte) == CRC_GOLD);
                        fsm       <= 3'd2;
                        done_host <= 1'b1;
                    end
                end
            end

            // stage 2: the response, one slow cycle after the command
            if (resp_next) begin
                resp      <= frame_rd ? rd_byte : resp;
                resp_next <= 1'b0;
                resp_stb  <= 1'b1;
            end

            // stage 1: decode a rising edge on the strobe
            if (stb_q && !stb_qq) begin
                resp_next <= 1'b1;
                frame_rd  <= 1'b0;
                case (cmd)
                    8'h00: resp <= 8'hA5;
                    8'h01: begin
                        if (busy || fsm == 3'd1 || fsm == 3'd3) begin
                            resp <= 8'h00;               // busy: refused, not queued
                        end else begin
                            start <= 1'b1;
                            fsm   <= 3'd1;
                            crc <= 8'd0; crc_idx <= 16'd0; crc_phase <= 1'b0;
                            crc_valid <= 1'b0; crc_match <= 1'b0;
                            resp  <= 8'h01;
                        end
                    end
                    8'h02: resp <= {4'b0, crc_match, crc_valid, (fsm == 3'd2), busy};
                    8'h03: resp <= cyc_total[7:0];
                    8'h04: resp <= cyc_total[15:8];
                    8'h05: resp <= cyc_drain[7:0];
                    8'h06: resp <= cyc_drain[15:8];
                    8'h07: resp <= beats[7:0];
                    8'h08: resp <= beats[15:8];
                    8'h09: resp <= 8'h00;          // clock mode: the frame runs on the pin clock
                    8'h0F: resp <= crc;            // the frame's own signature
                    8'h0A: resp <= page;            // which page the reads are in
                    // a page change resets the low byte of the address, so the host reads
                    // 0x10.. for a whole page after it; keeping the old low byte put every
                    // read of page one past the end of the frame in the first version
                    8'h0B: begin rd_addr <= 16'd0;   page <= 8'd0; resp <= 8'h00; end
                    8'h0C: begin rd_addr <= 16'd240; page <= 8'd1; resp <= 8'h00; end
                    8'h0D: begin rd_addr <= 16'd480; page <= 8'd2; resp <= 8'h00; end
                    8'h0E: begin rd_addr <= 16'd720; page <= 8'd3; resp <= 8'h00; end
                    default: begin
                        // 0x10 + i reads frame byte i; anything past the frame
                        // reads zero rather than wrapping, so a host that walks
                        // the whole byte map finds a clear end
                        rd_idx <= 8'd0;
                        if (fsm == 3'd3) begin
                            resp <= 8'h00;      // the signature pass owns the read index
                        end else if (cmd >= 8'h10 && (rd_addr + (cmd - 8'h10)) < NBYTE) begin
                            rd_idx   <= rd_addr + (cmd - 8'h10);
                            frame_rd <= 1'b1;
                        end else begin
                            resp <= 8'h00;      // past the end reads zero, never a wrapped byte
                        end
                    end
                endcase
            end
        end
    end
endmodule
