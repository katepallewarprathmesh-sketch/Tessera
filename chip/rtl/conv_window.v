`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// conv_window.v -- 3x3 sliding window front end for a 2D convolution.
//
// Why this exists
// ---------------
// The first version of this chip fed the array by *materialising* every 3x3
// patch (im2col). That works but it re-reads each pixel up to nine times and it
// forces the tap dimension to a whole tile, so a 9-tap kernel was padded to 16
// and 44% of the multiplier slots on that layer multiplied zeros.
//
// This block does what real convolution accelerators do instead: three line
// buffers hold the last three rows of the image, and per row three shift
// registers hold the last three columns. The taps for position (py,px) are
// therefore already sitting in registers, one pixel enters per cycle, and the
// window slides east with no re-reading and no patch materialisation.
//
//   din  -> line_buffer[0] -> line_buffer[1] -> line_buffer[2]
//              |                |                |
//             win[0][*]        win[1][*]        win[2][*]   (3 taps each)
//
// win[ky*3 + kx] is the tap value for the current output position.
// -----------------------------------------------------------------------------
module conv_window #(
    parameter integer W    = 8,     // pixel / activation width  (INT8)
    parameter integer IMG  = 8,     // image is IMG x IMG
    parameter integer CHAN = 1       // channels of the incoming feature map
) (
    input  wire                     clk,
    input  wire                     rst_n,
    input  wire                     load,        // start a new image: clear all buffers
    input  wire                     in_valid,    // din holds the next pixel
    input  wire signed [W-1:0]      din,         // raster scan order, row major
    output reg                      win_valid,   // window is aligned to an output position
    output reg  signed [9*W-1:0]    win_flat     // packed, not an unpacked port: yosys cannot parse
                                                  // an unpacked array in a port list. Lane (ky*3+kx)
                                                  // sits at win_flat[(ky*3+kx)*W +: W].
);
    // three line buffers, each IMG deep: rb[0] is the newest row
    reg signed [W-1:0] lb0 [0:IMG-1];
    reg signed [W-1:0] lb1 [0:IMG-1];
    reg signed [W-1:0] lb2 [0:IMG-1];

    // three column shift registers per row, so the window slides east for free
    reg signed [W-1:0] c00, c01, c02;   // row 2 (oldest)
    reg signed [W-1:0] c10, c11, c12;   // row 1
    reg signed [W-1:0] c20, c21, c22;   // row 0 (newest)

    reg [15:0] cnt;                     // pixel counter, raster order
    integer    k;

    wire [15:0] row = cnt / IMG;
    wire [15:0] col = cnt % IMG;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cnt       <= 16'd0;
            win_valid <= 1'b0;
            c00 <= 0; c01 <= 0; c02 <= 0;
            c10 <= 0; c11 <= 0; c12 <= 0;
            c20 <= 0; c21 <= 0; c22 <= 0;
            for (k = 0; k < IMG; k = k + 1) begin
                lb0[k] <= {W{1'b0}};
                lb1[k] <= {W{1'b0}};
                lb2[k] <= {W{1'b0}};
            end
        end else if (load) begin
            cnt       <= 16'd0;
            win_valid <= 1'b0;
            c00 <= 0; c01 <= 0; c02 <= 0;
            c10 <= 0; c11 <= 0; c12 <= 0;
            c20 <= 0; c21 <= 0; c22 <= 0;
            for (k = 0; k < IMG; k = k + 1) begin
                lb0[k] <= {W{1'b0}};
                lb1[k] <= {W{1'b0}};
                lb2[k] <= {W{1'b0}};
            end
        end else if (in_valid) begin
            // row rotation: everything shifts down one row buffer per image row
            if (col == 0) begin
                for (k = 0; k < IMG; k = k + 1) begin
                    lb2[k] <= lb1[k];
                    lb1[k] <= lb0[k];
                end
            end
            lb0[col] <= din;

            // column shift: oldest row first
            c02 <= c01; c01 <= c00; c00 <= lb2[col];
            c12 <= c11; c11 <= c10; c10 <= lb1[col];
            c22 <= c21; c21 <= c20; c20 <= din;

            cnt <= cnt + 16'd1;
            // a full 3x3 window exists from the third row, third column onward
            win_valid <= (row >= 16'd2) && (col >= 16'd2);
            win_flat[0*W +: W] <= c02; win_flat[1*W +: W] <= c01; win_flat[2*W +: W] <= c00;  // ky = 2 (oldest row)
            win_flat[3*W +: W] <= c12; win_flat[4*W +: W] <= c11; win_flat[5*W +: W] <= c10;
            win_flat[6*W +: W] <= c22; win_flat[7*W +: W] <= c21; win_flat[8*W +: W] <= c20;
        end else begin
            win_valid <= 1'b0;
        end
    end
endmodule
