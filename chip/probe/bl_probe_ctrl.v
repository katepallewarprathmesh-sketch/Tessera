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
// Two things therefore sit between the pins and the mesh:
//
//   a divider   KDIV bits of counter make a slow clock from clk_i, so the mesh
//               runs at clk_i / 2^KDIV and the host picks the rate. Everything,
//               including the command state machine, runs on that one divided
//               clock, so there is no clock domain crossing anywhere in this
//               file -- the host simply holds its strobe for 2^KDIV cycles,
//               which a host with a clock divider of its own can always do.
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
//   0x02  status              bit0 busy, bit1 done
//   0x03  cyc_total low       0x04 high
//   0x05  cyc_drain low       0x06 high
//   0x07  beats low           0x08 high
//   0x09  divider exponent    0..31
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
    parameter integer KDIV = 3          // mesh clock = clk_i / 2^KDIV
) (
    input  wire        clk_i,
    input  wire        rst_n_i,
    input  wire [7:0]  cmd,
    input  wire        cmd_stb,         // held for at least 2^KDIV clk_i cycles
    output reg  [7:0]  resp,
    output reg         resp_stb,        // one slow cycle, valid with resp
    output wire        busy_o,
    output wire        done_o,
    output wire        clk_mon       // the divided clock, on a pin, for a scope
);
    // ---------------------------------------------------------------- divider
    // A toggling register, not a gated clock: the register is the clock net's
    // only driver here, so place and route can see it as a generated clock and
    // a synthesis tool cannot turn it into a combinational hazard.
    // plain integer arithmetic, no part-select of a parameter: HALF[15:0] reads as X
    // in iverilog, the divide counter never matches, the slow clock never toggles, and
    // the whole command interface sits there looking synthesised
    localparam integer HALF = (KDIV <= 1) ? 1 : (1 << (KDIV - 1));

    reg [31:0] div_cnt;
    reg        clk_slow;

    always @(posedge clk_i or negedge rst_n_i) begin
        if (!rst_n_i) begin
            div_cnt  <= 16'd0;
            clk_slow <= 1'b0;
        end else if (div_cnt == HALF - 1) begin
            div_cnt  <= 16'd0;
            clk_slow <= ~clk_slow;
        end else begin
            div_cnt <= div_cnt + 16'd1;
        end
    end

    // ------------------------------------------------------------------- probe
    reg  [15:0] rd_idx;
    wire [7:0]  rd_byte;
    reg         start;
    wire        busy, done;
    wire [15:0] cyc_total, cyc_drain, beats;

    bl_probe #(.N(N), .W(W), .ACCW(ACCW), .MB(MB), .KLEN(KLEN)) probe (
        .clk(clk_slow), .rst_n(rst_n_i), .start(start),
        .dout(), .dout_valid(), .busy(busy), .done(done),
        .cyc_total(cyc_total), .cyc_drain(cyc_drain), .beats(beats),
        .rd_idx(rd_idx), .rd_byte(rd_byte)
    );

    // The divided clock goes out on a pin. On a probe die this is not a debugging luxury:
    // the frame's cycle counts are in the divided domain, and the first thing anyone
    // bring-up does is confirm on a scope that the divider sits where the host asked.
    assign clk_mon = clk_slow;
    assign busy_o = busy;
    assign done_o = done;

    // --------------------------------------------------------------- command
    // One strobe is one command, and the response always appears on the cycle
    // after the strobe is seen, not in the same cycle. That costs one slow clock
    // and buys a single protocol for every command: a frame byte has to be
    // indexed before it can be read, so a command that answered immediately would
    // be the only one that could not work at all.
    localparam integer NBYTE = (N*N*ACCW)/8;

    reg [15:0] rd_addr;                  // byte address: page * 240 + the command's low byte
    reg [7:0]  page;                     // which page that address is in, for read-back
    reg        stb_q, stb_qq;
    reg [1:0]  fsm;                      // 0 idle, 1 running, 2 done
    reg        frame_rd;                 // the strobe was a frame-byte read
    reg        resp_next;

    always @(posedge clk_slow or negedge rst_n_i) begin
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
        end else begin
            stb_q  <= cmd_stb;
            stb_qq <= stb_q;
            start  <= 1'b0;
            resp_stb <= 1'b0;

            if (start)    fsm <= 2'd1;
            else if (done) fsm <= 2'd2;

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
                        if (busy || fsm == 2'd1) begin
                            resp <= 8'h00;               // busy: refused, not queued
                        end else begin
                            start <= 1'b1;
                            fsm   <= 2'd1;
                            resp  <= 8'h01;
                        end
                    end
                    8'h02: resp <= {6'b0, (fsm == 2'd2), busy};
                    8'h03: resp <= cyc_total[7:0];
                    8'h04: resp <= cyc_total[15:8];
                    8'h05: resp <= cyc_drain[7:0];
                    8'h06: resp <= cyc_drain[15:8];
                    8'h07: resp <= beats[7:0];
                    8'h08: resp <= beats[15:8];
                    8'h09: resp <= KDIV[7:0];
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
                        if (cmd >= 8'h10 && (rd_addr + (cmd - 8'h10)) < NBYTE) begin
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
