`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// bank_mem.v -- banked, double buffered activation store.
//
// This is the memory subsystem the model in hardware/memory_arch.py describes,
// built so the model can be checked rather than believed.
//
// Structure
// ---------
// Two buffers, front and back. The DMA engine fills the back buffer while the
// mesh reads the front one; a swap pulse flips them when the front is finished.
// Each buffer is split into BANKS banks, and a bank serves one word per cycle.
//
// The interleave granularity GRAN decides which bank a word lives in:
//
//     bank(addr) = (addr / GRAN) % BANKS
//
// That single parameter is the difference between a fetch that takes one cycle
// and a fetch that takes eight. The activation fetch asks for eight pixels of the
// same channel, addresses base + lane*8. With GRAN = 8 they land in eight
// different banks and retire in a cycle. With GRAN = 1 they all land in the same
// bank, because 8 is a multiple of the bank count, and the fetch takes eight
// cycles. The weight fetch is the opposite way round: eight filter weights at
// stride 1 want GRAN = 1. Two stores, two layouts, and the testbench sweeps both.
//
// A lane whose bank is already spoken for in the same cycle is not served: its
// r_valid bit is low for that cycle and the requester retries. That is what a
// banked SRAM does, and the count of those cycles is what the model charges.
// -----------------------------------------------------------------------------
module bank_mem #(
    parameter integer DW    = 8,
    parameter integer BANKS = 8,
    parameter integer WORDS = 512,          // words per buffer
    parameter integer LANES = 8,
    parameter integer GRAN  = 8,            // interleave granularity
    parameter integer AB    = 16
) (
    input  wire                     clk,
    input  wire                     rst_n,
    // ---- DMA side: always writes the back buffer ---------------------------
    input  wire                     d_we,
    input  wire [AB-1:0]            d_addr,
    input  wire [DW-1:0]            d_data,
    // ---- compute side: one request per lane, one word per bank per cycle ---
    input  wire                     r_en,
    input  wire [LANES*AB-1:0]      r_addr,
    output reg  [LANES*DW-1:0]      r_data,
    output reg  [LANES-1:0]         r_valid,
    // ---- control and status ------------------------------------------------
    input  wire                     swap,       // front buffer is done
    output wire                     front,      // which buffer the compute side sees
    output wire [AB-1:0]            fill_level, // words written into the back buffer
    output wire [31:0]              conflicts,  // lane requests that had to wait
    output wire [15:0]              swaps
);

    localparam integer SPB = WORDS / BANKS;      // words per bank
    localparam integer TOTAL = 2 * WORDS;

    reg [DW-1:0] store [0:TOTAL-1];

    reg              front_q;
    reg [AB-1:0]     fill_q;
    reg [31:0]       conflict_q;
    reg [15:0]       swap_q;

    assign front      = front_q;
    assign fill_level = fill_q;
    assign conflicts  = conflict_q;
    assign swaps      = swap_q;

    // ---------------------------------------------------------------- mapping
    // Physical index of a word, worked out inline rather than in a function: this
    // Icarus build rejects integer typed function ports beyond the first, and the
    // arithmetic is short enough to read here.
    //
    //   bank = (addr / GRAN) % BANKS
    //   slot = (addr / (GRAN*BANKS)) * GRAN + (addr % GRAN)
    //   phys = buffer*WORDS + bank*SPB + slot
    //
    // Words are stored bank major inside each buffer, so bank b of buffer f owns
    // [f*WORDS + b*SPB, f*WORDS + (b+1)*SPB), which is what makes one access per
    // bank per cycle a real constraint rather than a bookkeeping entry.
    wire          back_q = ~front_q;

    // ------------------------------------------------------------------- DMA
    wire          d_in_range = (d_addr < WORDS);
    integer       d_bank, d_slot, d_phys;
    always @(*) begin
        d_bank = (d_addr / GRAN) % BANKS;
        d_slot = (d_addr / (GRAN * BANKS)) * GRAN + (d_addr % GRAN);
        d_phys = back_q * WORDS + d_bank * SPB + d_slot;
    end
    always @(posedge clk) begin
        if (d_we && d_in_range)
            store[d_phys] <= d_data;
    end

    // --------------------------------------------------------------- compute
    // One request per bank per cycle. Lanes are served in order, so a lane that
    // asks for a bank an earlier lane already asked for waits, and its valid bit
    // stays low this cycle.
    integer l, r_bank, r_slot, r_phys;
    reg [LANES-1:0]    grant;
    reg [BANKS-1:0]    busy_bank;
    integer            b;

    integer n_conflict;
    always @(*) begin
        grant = {LANES{1'b0}};
        busy_bank = {BANKS{1'b0}};
        n_conflict = 0;
        // walk lanes in reverse so lane 0 has the highest priority
        for (l = LANES - 1; l >= 0; l = l - 1) begin
            if (r_addr[l*AB +: AB] < WORDS) begin
                b = ((r_addr[l*AB +: AB]) / GRAN) % BANKS;
                if (!busy_bank[b]) begin
                    busy_bank[b] = 1'b1;
                    grant[l] = 1'b1;
                end else begin
                    n_conflict = n_conflict + 1;
                end
            end
        end
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            r_data     <= 0;
            r_valid    <= 0;
            front_q    <= 1'b1;      // buffer 0 is filled first, then swapped in
            fill_q     <= 0;
            conflict_q <= 32'd0;
            swap_q     <= 16'd0;
        end else begin
            r_valid <= {LANES{1'b0}};
            if (r_en) begin
                for (l = 0; l < LANES; l = l + 1) begin
                    if (grant[l]) begin
                        r_bank = ((r_addr[l*AB +: AB]) / GRAN) % BANKS;
                        r_slot = ((r_addr[l*AB +: AB]) / (GRAN * BANKS)) * GRAN
                                 + ((r_addr[l*AB +: AB]) % GRAN);
                        r_phys = front_q * WORDS + r_bank * SPB + r_slot;
                        r_data[l*DW +: DW] <= store[r_phys];
                        r_valid[l] <= 1'b1;
                    end
                end
                // A lane that was not granted is a bank conflict. Counted as a sum
                // in one assignment: separate non blocking increments to the same
                // register in a loop would only keep the last one.
                conflict_q <= conflict_q + n_conflict;
            end

            if (d_we && d_in_range && (d_addr + 1) > fill_q)
                fill_q <= d_addr + 1;

            if (swap) begin
                front_q <= ~front_q;
                fill_q  <= 0;
                swap_q  <= swap_q + 16'd1;
            end
        end
    end

endmodule
