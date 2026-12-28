"""A bench per interface, generated from the description.

The reference bench in `chip/tb/tb_systolic_array.v` is the contract the whole project is
built on, and it is not edited: it drives one size, one `klen`, one stimulus schedule, and
every candidate is decided by it. That is the right thing for a reference, and it is also
why the search space ran out at generation 3 — any structure that changes the interface
cannot be decided by a bench that hard-codes the interface.

This module emits the other half. Given a description it writes a self-checking bench for
that description's *port contract*, with the golden model inside it, parameterised over the
array size at elaboration and over `klen` at run time. A candidate whose contract has no
emitter here is refused before any RTL exists, because a design that cannot be decided is
not a candidate; it is a proposal.

What the generated bench does that the reference bench does not:

    * it drives `klen` as a value, not as a constant equal to N, so the latency rule
      `2N + klen - 2` is checked where it is a rule and not where it is an accident
    * it instantiates the emitted RTL at the size the candidate claims, so an 8 by 8
      candidate is decided on an 8 by 8 array and not only on the bench's 4 by 4
    * it counts cycles from the start pulse to `out_valid` per configuration and prints
      the count next to the declared number, so the report carries the comparison
    * it keeps the reference bench's summary lines, so the same claim parser reads both

The bench is SystemVerilog (-g2012), which is what iverilog and every commercial simulator
read. The emitted *RTL* stays Verilog-2005 because the mapper is the constraint there; a
test bench is not mapped, so the constraint does not apply to it and the wider language is
worth having.
"""

from __future__ import annotations

import os
from typing import Dict, Iterable, Sequence, Tuple

from genesis.schema import ArchSpec, Illegal

# ---------------------------------------------------------------------- contracts
# A contract is the port list plus the stimulus schedule that drives it. The reference
# bench is the definition of "gen0": if this dict and that file ever disagree, the file
# wins and this module is wrong.
CONTRACTS: Dict[str, str] = {
    "gen0": "start, klen, in_valid, a_col, b_row -> c_flat, out_valid; "
            "one tap per cycle, drain with zeros",
    "half_rate": "the same pins as gen0, and the driver holds each tap for two cycles: "
                 "the contract a fabric that consumes one tap per step can actually keep up "
                 "with, so it needs no elastic buffer at all",
    "stream_burst": "one start pulse and a tap stream that never stops, with the tile handed "
                    "back one anti-diagonal per cycle straight from the accumulators: no result "
                    "registers, and the consumer assembles the tile from 2N-1 cycles",
    "stream_wide": "the burst contract on a wide port: two taps arrive a cycle, so the tile "
                   "period is klen/2 cycles and the same 2N-1 cycle burst hands out klen taps "
                   "worth of results",
    "stream_out": "one start pulse and then a tap stream that never stops: tile t's k-th "
                  "tap at step t*KLE + k, one tap every two cycles, out_valid pulsing once "
                  "per tile. The tile length is a build time parameter, so the tile counter "
                  "wraps on a constant",
}

# The klen values a generated bench drives by default: below N, at N, and far above N.
# Below N exercises a short dot product the reference bench never asks for; above N is the
# case that matters commercially, because a 16-tap dot product on an 8 by 8 array is two
# passes over the same accumulators and should not need a second array.
DEFAULT_KLENS: Tuple[int, ...] = (2, 4, 6, 8, 12, 16)


def refuse_unknown(spec: ArchSpec) -> None:
    """A contract with no bench is refused, and says which contracts exist."""
    port = getattr(spec.fabric, "port", "gen0")
    if port not in CONTRACTS:
        raise Illegal(
            f"port contract {port!r} has no bench emitter: a candidate that cannot be "
            f"decided is not a candidate. Known contracts: {sorted(CONTRACTS)}")


def _klens(spec: ArchSpec, klens: Iterable[int]) -> Tuple[int, ...]:
    """The klen list, filtered to what this description's rule can be evaluated at."""
    n = max(spec.fabric.rows, spec.fabric.cols)
    out = []
    for k in klens:
        k = int(k)
        if k < 1:
            continue
        if k not in out:
            out.append(k)
    return tuple(out or (n,))


def emit_bench(spec: ArchSpec,
               klens: Sequence[int] = DEFAULT_KLENS,
               tiles: int = 8,
               seed: int = 0x1234_5678,
               size: int = 0,
               respect_limit: bool = True) -> str:
    """Emit the self-checking bench for this description's contract.

    size: the array size to instantiate. 0 means the size the candidate claims, which is
    the point of the exercise -- the reference bench can only drive its own 4 by 4.
    respect_limit: skip klen values beyond the description's own declared input limit. A
    candidate must not be failed for a question it declared it cannot answer; the contract
    sweep turns this off on purpose, to check that the declared limit is the real one.
    """
    refuse_unknown(spec)
    f = spec.fabric
    n = int(size) or max(f.rows, f.cols)
    w, a = f.pe.width, f.acc.width
    ks = _klens(spec, klens)
    limit = f.klen_limit(n)
    if respect_limit and limit:
        kept = tuple(k for k in ks if k <= limit)
        ks = kept or (min(ks),)
    rate = 2 if getattr(f, "port", "gen0") == "half_rate" else 1
    kmax = max(ks)
    kmax = max(kmax, n)
    lat_rule = f.latency_rule()

    def declared(k: int) -> int:
        return f.latency_at(n, k)

    decl = ", ".join(str(declared(k)) for k in ks)
    klist = ", ".join(str(k) for k in ks)
    limit_note = (f"declared input limit klen <= {limit}" if limit
                  else "no declared input limit")
    kl_lines = "\n".join(f"        klen_list[{i}] = {k};" for i, k in enumerate(ks))
    decl_lines = "\n".join(f"        declared_list[{i}] = {declared(k)};"
                            for i, k in enumerate(ks))

    return f"""`timescale 1ns/1ps
// ---------------------------------------------------------------------------------------
// Generated bench for {spec.name} [{spec.digest()}] -- contract {getattr(f, 'port', 'gen0')}
//
// Not hand written, and not to be edited: it is regenerated from the description, and the
// ledger hashes it as part of the claim. The golden model is computed here, at run time,
// from the same numbers that are driven into the array -- a pass means the hardware
// produced A*B at the documented lane index i*N+j, not that two reversals cancelled.
//
// Latency contract: {lat_rule}
//   at N = {n}: {decl} cycles for klen = {klist}
// Port pacing: one tap every {rate} cycle(s). {limit_note}
// ---------------------------------------------------------------------------------------
module tb_genesis_bench;

    localparam int N      = {n};
    localparam int W      = {w};
    localparam int ACCW   = {a};
    localparam int NK     = {len(ks)};
    localparam int KMAX   = {kmax};
    localparam int TILES  = {int(tiles)};
    localparam int SEED0  = 32'h{int(seed) & 0xffff_ffff:08x};
    localparam int RATE   = {rate};   // port cycles per tap: 1 for gen0, 2 for half_rate

    logic                 clk = 0;
    logic                 rst_n = 0;
    logic                 start = 0;
    logic                 in_valid = 0;
    logic [N*W-1:0]       a_col = '0;
    logic [N*W-1:0]       b_row = '0;
    logic [N*N*ACCW-1:0]  c_flat;
    logic                 out_valid;

    int                   klen_q;

    // stimulus and golden model, plain unpacked storage (no bit-order games)
    logic signed [W-1:0]  A [0:N*KMAX-1];
    logic signed [W-1:0]  B [0:KMAX*N-1];
    longint signed        G [0:N*N-1];

    int                   klen_list [0:NK-1];
    int                   declared_list [0:NK-1];

    int                   k, i, j, idx, tile, ket, nk;
    int                   errors, checked, tiles_done, macs;
    int                   err_cfg;          // mismatches in the current klen
    int                   seed;
    int                   cyc;              // cycles since the start pulse
    int                   lat_counted;      // count for the current configuration
    int                   lat_at_n;         // the count at klen = N, for the summary line
    bit                   lat_bad;
    bit                   counting;         // the counter runs from start to out_valid

    // The definition of latency this bench uses is the one the reference bench documents:
    // cycles from the start pulse to the cycle in which the result is valid. It is a
    // counting block rather than arithmetic in the task, so the count cannot drift with the
    // shape of the drive sequence.
    always @(posedge clk) if (counting) cyc <= cyc + 1;

    always #0.5 clk = ~clk;                 // 1 GHz

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) dut (
        .clk(clk), .rst_n(rst_n), .start(start), .in_valid(in_valid),
        .klen(klen_q[15:0]), .a_col(a_col), .b_row(b_row),
        .c_flat(c_flat), .out_valid(out_valid)
    );

    // ---------------------------------------------------------------- golden model
    function automatic longint signed elem_c(input int ii, input int jj, input int kl);
        longint signed acc;
        int kk;
        begin
            acc = 0;
            for (kk = 0; kk < kl; kk = kk + 1)
                acc = acc + longint'(A[ii*KMAX + kk]) * longint'(B[kk*N + jj]);
            elem_c = acc;
        end
    endfunction

    function automatic [15:0] klen_of(input int e);
        klen_of = 16'(klen_list[e]);
    endfunction

    task automatic fill_golden(input int kl);
        int ii, jj;
        begin
            for (ii = 0; ii < N; ii = ii + 1)
                for (jj = 0; jj < N; jj = jj + 1)
                    G[ii*N + jj] = elem_c(ii, jj, kl);
        end
    endtask

    // ---------------------------------------------------------------- one tile
    task automatic run_tile(input int kl, input int corner);
        int ii, jj, t, r;
        begin
            for (idx = 0; idx < N*KMAX; idx = idx + 1) begin
                if (idx < N*kl) A[idx] = (corner != 0) ? ((idx[0]) ? 8'sd127 : -8'sd128)
                                                       : $random(seed) % 9;
                else            A[idx] = '0;
            end
            for (idx = 0; idx < kl*N; idx = idx + 1) begin
                if (idx < kl*N) B[idx] = (corner != 0) ? ((idx[1]) ? 8'sd127 : -8'sd128)
                                                       : $random(seed) % 9;
                else            B[idx] = '0;
            end
            fill_golden(kl);

            @(negedge clk);
            start = 1;
            klen_q = 16'(kl);
            cyc = 0;
            counting = 1'b1;
            @(negedge clk);
            start = 0;

            for (k = 0; k < kl; k = k + 1) begin
                in_valid = 1;
                for (ii = 0; ii < N; ii = ii + 1) a_col[ii*W +: W] = A[ii*KMAX + k];
                for (jj = 0; jj < N; jj = jj + 1) b_row[jj*W +: W] = B[k*N + jj];
                for (r = 0; r < RATE; r = r + 1) @(negedge clk);
            end
            in_valid = 0;
            a_col = '0;                        // drain with zeros: stale operands must not
            b_row = '0;                        // keep multiplying into an accumulator

            // wait for the result; the counter has been running since the start pulse
            while (out_valid !== 1'b1) begin
                @(negedge clk);
                if (cyc > 4000) begin
                    $display("RESULT: TIMEOUT -- out_valid never asserted at klen %0d", kl);
                    $finish;
                end
            end
            counting = 1'b0;
            // the edge that samples the start pulse is cycle zero of the operation, not
            // cycle one: without this the count is one higher than the contract at every
            // configuration, which is a definition, not a disagreement
            lat_counted = cyc - 1;
            if (kl == N) lat_at_n = lat_counted;
            if (lat_counted !== declared_list[nk]) lat_bad = 1'b1;

            for (ii = 0; ii < N; ii = ii + 1)
                for (jj = 0; jj < N; jj = jj + 1) begin
                    idx = ii*N + jj;
                    checked = checked + 1;
                    if (longint'($signed(c_flat[idx*ACCW +: ACCW])) !== G[idx]) begin
                        if (errors < 8)
                            $display("  MISMATCH klen %0d tile %0d C[%0d][%0d] = %0d, expected %0d",
                                     kl, tile, ii, jj,
                                     longint'($signed(c_flat[idx*ACCW +: ACCW])), G[idx]);
                        errors = errors + 1;
                        err_cfg = err_cfg + 1;
                    end
                end
            macs = macs + N*N*kl;
            tiles_done = tiles_done + 1;
            @(negedge clk);
        end
    endtask

    // ---------------------------------------------------------------- the sweep
    initial begin
{kl_lines}
{decl_lines}

        seed = SEED0;
        errors = 0; checked = 0; tiles_done = 0; macs = 0; lat_bad = 1'b0;
        counting = 1'b0; cyc = 0; err_cfg = 0; lat_at_n = 0;

        repeat (3) @(posedge clk);
        rst_n = 1;

        for (nk = 0; nk < NK; nk = nk + 1) begin
            err_cfg = 0;
            for (tile = 0; tile < TILES; tile = tile + 1) begin
                $display("[sweep] begin klen %0d tile %0d", klen_list[nk], tile);
                run_tile(klen_list[nk], (tile == 0));
            end
            $display("klen %0d  N %0d  tiles %0d  checked %0d  declared %0d  counted %0d  mismatches %0d  %s",
                     klen_list[nk], N, TILES, N*N*TILES, declared_list[nk], lat_counted, err_cfg,
                     (lat_counted === declared_list[nk]) ? "LATENCY AGREES" : "LATENCY DISAGREES");
        end

        $display("tiles %0d, accumulators checked %0d, MACs exercised %0d",
                 tiles_done, checked, macs);
        $display("klen sweep {klist} declared {decl} cycles at N {n}");
        // the same summary line the reference bench prints, so one parser reads both logs;
        // it is the *counted* latency at klen = N, not a restatement of the rule
        $display("latency %0d cycles per tile", lat_at_n);
        if (errors == 0 && !lat_bad) $display("RESULT: PASS");
        else if (errors != 0)        $display("RESULT: FAIL (%0d mismatches)", errors);
        else                         $display("RESULT: FAIL (a counted latency disagreed)");
        $finish;
    end
endmodule
"""


def write_bench(spec: ArchSpec, outdir: str, **kw) -> str:
    """Emit the bench next to the candidate's RTL and return the path."""
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, "bench_gen.sv")
    port = getattr(spec.fabric, "port", "gen0")
    if port == "stream_out":
        text = emit_stream_bench(spec, tiles=kw.get("tiles", 8),
                                 seed=kw.get("seed", 0x1234_5678))
    elif port in ("stream_burst", "stream_wide"):
        text = emit_burst_bench(spec, tiles=kw.get("tiles", 8),
                                seed=kw.get("seed", 0x1234_5678))
    else:
        text = emit_bench(spec, **kw)
    with open(path, "w") as fh:
        fh.write(text)
    return path


# ---------------------------------------------------------------- streaming contract
STREAM_BENCH = """`timescale 1ns/1ps
// ---------------------------------------------------------------------------------------
// Generated streaming bench for {name} [{digest}] -- contract stream_out
//
// The contract: one start pulse, then the taps never stop. Tile t's k-th tap is presented at
// step t*KLE + k, one tap every {rate} cycle(s), and the array pulses out_valid once per
// tile with that tile's results on c_flat. Nothing goes idle between tiles, so the number
// that matters is the interval between pulses, not the latency of the first one.
//
// Both are measured here and both are printed. The golden model is computed in this file
// from the same numbers that are driven into the array.
// ---------------------------------------------------------------------------------------
module tb_genesis_stream;

    localparam int N      = {n};
    localparam int W      = {w};
    localparam int ACCW   = {a};
    localparam int KLE    = {kle};      // the tile length this fabric was built for
    localparam int TILES  = {tiles};
    localparam int RATE   = {rate};
    localparam int SEED0  = 32'h{seed:08x};

    logic                 clk = 0;
    logic                 rst_n = 0;
    logic                 start = 0;
    logic                 in_valid = 0;
    logic [15:0]          klen_q = KLE;
    logic [N*W-1:0]       a_col = '0;
    logic [N*W-1:0]       b_row = '0;
    logic [N*N*ACCW-1:0]  c_flat;
    logic                 out_valid;

    logic signed [W-1:0]  A [0:TILES*N*KLE-1];
    logic signed [W-1:0]  B [0:TILES*KLE*N-1];
    longint signed        G [0:TILES*N*N-1];

    int seed, t, k, i, j, idx, e, r;
    int errors, checked, macs;
    int cyc, first_pulse, last_pulse, pulses, lat_first, interval, drain;
    logic counting;

    always #0.5 clk = ~clk;
    always @(posedge clk) if (counting) cyc <= cyc + 1;

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) dut (
        .clk(clk), .rst_n(rst_n), .start(start), .in_valid(in_valid),
        .klen(klen_q[15:0]), .a_col(a_col), .b_row(b_row),
        .c_flat(c_flat), .out_valid(out_valid)
    );

    function automatic longint signed elem_c(input int tt, input int ii, input int jj);
        longint signed acc;
        int kk;
        begin
            acc = 0;
            for (kk = 0; kk < KLE; kk = kk + 1)
                acc = acc + longint'(A[(tt*N + ii)*KLE + kk]) * longint'(B[(tt*KLE + kk)*N + jj]);
            elem_c = acc;
        end
    endfunction

    task automatic check_tile(input int tt);
        int ii, jj;
        begin
            for (ii = 0; ii < N; ii = ii + 1)
                for (jj = 0; jj < N; jj = jj + 1) begin
                    idx = ii*N + jj;
                    checked = checked + 1;
                    if (longint'($signed(c_flat[idx*ACCW +: ACCW])) !== G[tt*N*N + idx]) begin
                        if (errors < 8)
                            $display("  MISMATCH tile %0d C[%0d][%0d] = %0d, expected %0d",
                                     tt, ii, jj,
                                     longint'($signed(c_flat[idx*ACCW +: ACCW])),
                                     G[tt*N*N + idx]);
                        errors = errors + 1;
                    end
                end
            macs = macs + N*N*KLE;
        end
    endtask

    initial begin
        seed = SEED0;
        errors = 0; checked = 0; macs = 0; pulses = 0; counting = 1'b0;
        first_pulse = -1; last_pulse = -1; lat_first = -1; interval = -1;

        // stimulus: every tile's taps, generated up front so the golden model and the drive
        // are the same numbers
        for (e = 0; e < TILES*N*KLE; e = e + 1)
            A[e] = $random(seed) % 9;
        for (e = 0; e < TILES*KLE*N; e = e + 1)
            B[e] = $random(seed) % 9;
        // tile 0 is the corner case: every entry at an INT8 extreme
        for (e = 0; e < N*KLE; e = e + 1) A[e] = (e[0]) ? 8'sd127 : -8'sd128;
        for (e = 0; e < KLE*N; e = e + 1) B[e] = (e[1]) ? 8'sd127 : -8'sd128;
        for (t = 0; t < TILES; t = t + 1)
            for (i = 0; i < N; i = i + 1)
                for (j = 0; j < N; j = j + 1)
                    G[t*N*N + i*N + j] = elem_c(t, i, j);

        repeat (3) @(posedge clk);
        rst_n = 1;

        @(negedge clk);
        start = 1;
        cyc = 0; counting = 1'b1;
        @(negedge clk);
        start = 0;

        // the stream: tile t's k-th tap at step t*KLE + k, no gap between tiles
        for (e = 0; e < TILES*KLE; e = e + 1) begin
            in_valid = 1;
            t = e / KLE; k = e % KLE;
            for (i = 0; i < N; i = i + 1) a_col[i*W +: W] = A[(t*N + i)*KLE + k];
            for (j = 0; j < N; j = j + 1) b_row[j*W +: W] = B[(t*KLE + k)*N + j];
            for (r = 0; r < RATE; r = r + 1) begin
                @(negedge clk);
                if (out_valid === 1'b1) begin
                    if (first_pulse < 0) begin
                        first_pulse = cyc; lat_first = cyc - 1;
                    end
                    last_pulse = cyc;
                    if (pulses < TILES) check_tile(pulses);
                    pulses = pulses + 1;
                end
            end
        end
        // let the last tiles drain
        in_valid = 0; a_col = '0; b_row = '0;
        // The drain budget is derived from this fabric's own tile, not a constant. The last
        // tile's taps are still in flight when the stream stops, so it needs up to KLE cycles
        // for them to finish and up to 2N-1 more to hand the diagonals out. A fixed 4000 here
        // decided a 256 tap candidate correctly and reported a 1024 tap one as seven tiles of
        // eight: a bench that cannot decide the candidate it was generated for is not evidence.
        drain = cyc + 3*KLE + 2*N + 64;
        while (pulses < TILES && cyc < drain) begin
            @(negedge clk);
            if (out_valid === 1'b1) begin
                if (first_pulse < 0) begin first_pulse = cyc; lat_first = cyc - 1; end
                last_pulse = cyc;
                if (pulses < TILES) check_tile(pulses);
                pulses = pulses + 1;
            end
        end
        counting = 1'b0;
        if (pulses > 1) interval = (last_pulse - first_pulse) / (pulses - 1);

        $display("stream tiles %0d, accumulators checked %0d, MACs exercised %0d",
                 pulses, checked, macs);
        // The contract number is the interval, not the first tile: a streaming array is
        // never asked how long one tile takes, only how often tiles come out. The fill is
        // reported underneath so nothing is hidden, but it is not what was promised.
        $display("latency %0d cycles per tile", (interval < 0) ? 0 : interval);
        $display("stream interval %0d cycles per tile  (build time klen %0d, %0d taps per tile)",
                 interval, KLE, KLE);
        $display("fill only: the first finished tile appeared at %0d cycles",
                 (lat_first < 0) ? 0 : lat_first);
        if (pulses != TILES)
            $display("RESULT: FAIL (%0d tiles arrived, %0d expected)", pulses, TILES);
        else if (errors == 0)
            $display("RESULT: PASS");
        else
            $display("RESULT: FAIL (%0d mismatches)", errors);
        $finish;
    end

    initial begin
        #400000;
        $display("RESULT: TIMEOUT -- %0d of %0d tiles arrived", pulses, TILES);
        $finish;
    end
endmodule
"""


def emit_stream_bench(spec: ArchSpec, tiles: int = 8, seed: int = 0x1234_5678) -> str:
    """The bench for the streaming contract: one start, T tiles back to back."""
    refuse_unknown(spec)
    f = spec.fabric
    if getattr(f, "port", "gen0") != "stream_out":
        raise Illegal("emit_stream_bench is for the streaming contract only")
    return STREAM_BENCH.format(
        name=spec.name, digest=spec.digest(), n=max(f.rows, f.cols), w=f.pe.width,
        a=f.pe.acc_width, kle=int(f.klen_build), tiles=int(tiles),
        rate=2 if f.multiplex == "share2" else 1, seed=int(seed) & 0xFFFFFFFF)

# ------------------------------------------------------- burst contract
BURST_BENCH = """`timescale 1ns/1ps
// ---------------------------------------------------------------------------------------
// Generated burst bench for {name} [{digest}] -- contract {contract}
//
// The contract: one start pulse, then a tap stream that never stops, and a tile handed back
// one anti-diagonal per cycle. Cycle d of each burst carries the elements whose row plus
// column equals d, straight from their accumulators, with zeros everywhere else. The tile is
// complete on the last cycle of the burst, so this bench assembles it and checks every
// accumulator of it, then measures the interval between the ends of consecutive bursts.
// ---------------------------------------------------------------------------------------
module tb_genesis_burst;

    localparam int N      = {n};
    localparam int W      = {w};
    localparam int ACCW   = {a};
    localparam int KLE    = {kle};
    localparam int TILES  = {tiles};
    localparam int SEED0  = 32'h{seed:08x};
    localparam int BURST  = 2*N - 1;
{tpc_params}
    logic                 clk = 0;
    logic                 rst_n = 0;
    logic                 start = 0;
    logic                 in_valid = 0;
    logic [15:0]          klen_q = KLE;
    logic [N*W-1:0]       a_col = '0;
    logic [N*W-1:0]       b_row = '0;
{port2}    logic [N*N*ACCW-1:0]  c_flat;
    logic                 out_valid;

    logic signed [W-1:0]  A [0:TILES*N*{taps}-1];
    logic signed [W-1:0]  B [0:TILES*{taps}*N-1];
    longint signed        G [0:TILES*N*N-1];

    int seed, t, k, i, j, idx, e, d{extra_int};
    int errors, checked, macs;
    int cyc, pulses, lat_first, last_pulse, first_end, interval, drain;
    logic counting;

    always #0.5 clk = ~clk;
    always @(posedge clk) if (counting) cyc <= cyc + 1;

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) dut (
        .clk(clk), .rst_n(rst_n), .start(start), .in_valid(in_valid),
        .klen(klen_q[15:0]), .a_col(a_col), .b_row(b_row),
{conn2}        .c_flat(c_flat), .out_valid(out_valid)
    );

    function automatic longint signed elem_c(input int tt, input int ii, input int jj);
        longint signed acc;
        int kk;
        begin
            acc = 0;
            for (kk = 0; kk < KLE; kk = kk + 1)
{golden}
            elem_c = acc;
        end
    endfunction

    // the tile buffer: assembled one anti-diagonal at a time, checked when the burst ends
    longint signed C [0:TILES*N*N-1];

    // one diagonal of the burst lands in the tile buffer
    task automatic take_diagonal(input int dd, input int tt);
        int ii, jj;
        begin
            for (ii = 0; ii < N; ii = ii + 1) begin
                jj = dd - ii;
                if (jj >= 0 && jj < N)
                    C[tt*N*N + ii*N + jj] = $signed(c_flat[(ii*N + jj)*ACCW +: ACCW]);
            end
        end
    endtask

    task automatic check_tile(input int tt);
        int ii, jj;
        begin
            for (ii = 0; ii < N; ii = ii + 1)
                for (jj = 0; jj < N; jj = jj + 1) begin
                    idx = ii*N + jj;
                    checked = checked + 1;
                    if (C[tt*N*N + idx] !== G[tt*N*N + idx]) begin
                        if (errors < 8)
                            $display("  MISMATCH tile %0d C[%0d][%0d] = %0d, expected %0d",
                                     tt, ii, jj, C[tt*N*N + idx], G[tt*N*N + idx]);
                        errors = errors + 1;
                    end
                end
            macs = macs + {macs};
        end
    endtask

    initial begin
        seed = SEED0;
        errors = 0; checked = 0; macs = 0; pulses = 0; counting = 1'b0;
        last_pulse = -1; first_end = -1; lat_first = -1; interval = -1; d = 0;

        for (e = 0; e < TILES*N*{taps}; e = e + 1) A[e] = $random(seed) % 9;
        for (e = 0; e < TILES*{taps}*N; e = e + 1) B[e] = $random(seed) % 9;
        // tile 0 is the corner case: every entry at an INT8 extreme
        for (e = 0; e < N*{taps}; e = e + 1) A[e] = (e[0]) ? 8'sd127 : -8'sd128;
        for (e = 0; e < {taps}*N; e = e + 1) B[e] = (e[1]) ? 8'sd127 : -8'sd128;
        for (t = 0; t < TILES; t = t + 1)
            for (i = 0; i < N; i = i + 1)
                for (j = 0; j < N; j = j + 1)
                    G[t*N*N + i*N + j] = elem_c(t, i, j);

        repeat (3) @(posedge clk);
        rst_n = 1;

        @(negedge clk);
        start = 1;
        cyc = 0; counting = 1'b1;
        @(negedge clk);
        start = 0;

        for (e = 0; e < TILES*KLE; e = e + 1) begin
            in_valid = 1;
            t = e / KLE; k = e % KLE;
            for (i = 0; i < N; i = i + 1) a_col[i*W +: W] = A[(t*N + i)*{taps} + {tapoff}];
            for (j = 0; j < N; j = j + 1) b_row[j*W +: W] = B[(t*{taps} + {tapoff})*N + j];
{drive2}            @(negedge clk);
            if (out_valid === 1'b1) begin
                if (lat_first < 0) lat_first = cyc - d - 1;
                take_diagonal(d, pulses);
                if (d == BURST - 1) begin
                    last_pulse = cyc;
                    if (first_end < 0) first_end = cyc;
                    if (pulses < TILES) check_tile(pulses);
                    pulses = pulses + 1;
                    d = 0;
                end else
                    d = d + 1;
            end
        end
        in_valid = 0; a_col = '0; b_row = '0;{clear2}
        // derived from the tile, for the reason given in the streaming bench above
        drain = cyc + 3*KLE + 2*BURST + 64;
        while (pulses < TILES && cyc < drain) begin
            @(negedge clk);
            if (out_valid === 1'b1) begin
                if (lat_first < 0) lat_first = cyc - d - 1;
                take_diagonal(d, pulses);
                if (d == BURST - 1) begin
                    last_pulse = cyc;
                    if (first_end < 0) first_end = cyc;
                    if (pulses < TILES) check_tile(pulses);
                    pulses = pulses + 1;
                    d = 0;
                end else
                    d = d + 1;
            end
        end
        counting = 1'b0;
        if (pulses > 1) interval = (last_pulse - first_end) / (pulses - 1);

        $display("stream tiles %0d, accumulators checked %0d, MACs exercised %0d",
                 pulses, checked, macs);
        $display("latency %0d cycles per tile", (interval < 0) ? 0 : interval);
        $display("burst %0d cycles of %0d taps per tile, one diagonal per cycle",
                 BURST, {taps});
        $display("fill only: the first finished tile appeared at %0d cycles",
                 (lat_first < 0) ? 0 : lat_first);
        if (pulses != TILES)
            $display("RESULT: FAIL (%0d tiles arrived, %0d expected)", pulses, TILES);
        else if (errors == 0)
            $display("RESULT: PASS");
        else
            $display("RESULT: FAIL (%0d mismatches)", errors);
        $finish;
    end

    initial begin
        #400000;
        $display("RESULT: TIMEOUT -- %0d of %0d tiles arrived", pulses, TILES);
        $finish;
    end
endmodule
"""


def emit_burst_bench(spec: ArchSpec, tiles: int = 8, seed: int = 0x1234_5678) -> str:
    """The bench for the burst contracts, one tap a cycle and two.

    `stream_burst` hands over one tap a cycle and this is exactly the tile assembler
    generation 7 signed. `stream_wide` hands over two, so the bench drives a second operand
    pair, the golden model sums the pair into the same window, and the tile still arrives
    after KLE cycles with a 2N-1 cycle burst in it -- the interval is the same number of
    cycles for twice the taps, and that is the claim being measured rather than assumed.
    """
    refuse_unknown(spec)
    f = spec.fabric
    port = getattr(f, "port", "gen0")
    if port not in ("stream_burst", "stream_wide"):
        raise Illegal("emit_burst_bench is for the burst contracts only")
    tpc = int(getattr(f, "taps_per_cycle", 1)) or 1
    wide = tpc > 1
    if wide and port != "stream_wide":
        raise Illegal("two taps a cycle needs the wide contract")
    if wide:
        golden = ("                for (tk = 0; tk < TPC; tk = tk + 1)\n"
                  "                    acc = acc + longint'(A[(tt*N + ii)*KLE*TPC + kk*TPC + tk])\n"
                  "                              * longint'(B[(tt*KLE*TPC + kk*TPC + tk)*N + jj]);")
        drive2 = ("            for (i = 0; i < N; i = i + 1) a_col2[i*W +: W] = "
                  "A[(t*N + i)*KLE*2 + k*2 + 1];\n"
                  "            for (j = 0; j < N; j = j + 1) b_row2[j*W +: W] = "
                  "B[(t*KLE*2 + k*2 + 1)*N + j];\n")
    else:
        golden = ("                acc = acc + longint'(A[(tt*N + ii)*KLE + kk]) "
                  "* longint'(B[(tt*KLE + kk)*N + jj]);")
        drive2 = ""
    return BURST_BENCH.format(
        name=spec.name, digest=spec.digest(), contract=port,
        n=max(f.rows, f.cols), w=f.pe.width,
        a=f.pe.acc_width, kle=int(f.klen_build) // tpc, tiles=int(tiles),
        seed=int(seed) & 0xFFFFFFFF,
        tpc_params=("    localparam int TPC    = 2;   // taps the port hands over a cycle\n"
                    "    localparam int TAPS   = KLE*TPC;   // taps per tile\n" if wide else ""),
        port2=("    logic [N*W-1:0]       a_col2 = '0;\n"
               "    logic [N*W-1:0]       b_row2 = '0;\n" if wide else ""),
        conn2=("        .a_col2(a_col2), .b_row2(b_row2),\n" if wide else ""),
        extra_int=(", tk" if wide else ""),
        golden=golden, macs=("N*N*KLE*TPC" if wide else "N*N*KLE"),
        taps=("KLE*TPC" if wide else "KLE"),
        tapoff=("k*TPC" if wide else "k"),
        drive2=drive2,
        clear2=(" a_col2 = '0; b_row2 = '0;" if wide else ""))
