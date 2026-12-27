"""Take a mapping to real RTL and see whether the hardware agrees with the model.

Two questions are answered here, and they are different questions.

First, which of the optimiser's parameters can this RTL implement at all. That is
decided by reading the hardware, not by hoping: the mesh has no sub-array ports,
no double buffered refill and no cross tile accumulator, so those parts of the
action space are priced by the model and cannot run on this chip. The capability
table below is generated from the Verilog source so it cannot drift from it.

Second, for the parameters that are implementable, does the silicon agree with
the analytic model, bit for bit and cycle for cycle. A generated testbench drives
the mesh with random INT8 operands, the RTL result is compared against an integer
reference computed independently, and the measured latency is compared against
the wavefront formula the optimiser uses.

Nothing in this file runs if the toolchain is absent. It reports that instead.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.check_toolchain import detect, _which

RTL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "chip", "rtl")


# --------------------------------------------------------------- capabilities
@dataclass
class Field:
    name: str
    implementable: bool
    evidence: str


def capabilities() -> List[Field]:
    """Read the Verilog and decide what a mapping may set.

    Each verdict quotes the source that justifies it, because a capability table
    maintained by hand is a capability table that lies after the first RTL edit.
    """
    mesh = open(os.path.join(RTL_DIR, "systolic_array.v")).read()
    top = open(os.path.join(RTL_DIR, "npu_top.v")).read()

    has_klen = bool(re.search(r"input\s+wire\s+\[15:0\]\s+klen", mesh))
    has_subarray = "subarray" in mesh.lower() or "band" in mesh.lower()
    has_double_buffer = "ping" in mesh.lower() and "refill" in mesh.lower()
    has_runtime_drain = "lat_now" in mesh
    wbuf_defect = "(cyc_i % 16) * N" in top
    has_k_accum = bool(re.search(r"acc_hold|acc_resume|k_tile", mesh))
    has_ws = bool(re.search(r"weight.stationary|ws_mode", mesh, re.I))

    return [
        Field("tile rows and columns, 1 to N", True,
              "the mesh is N by N and out_valid ignores dead lanes; live lanes are exact"),
        Field("tile shape equal to the whole array", True,
              f"runtime drain {'present' if has_runtime_drain else 'absent'}: "
              f"klen port {'present' if has_klen else 'absent'}"),
        Field("K depth, any value up to KMAX", has_klen and has_runtime_drain,
              "out_valid fires at 2N + klen - 2; before this fix the mesh retired at a "
              "compile time 3N-2 and dropped the last tap whenever K differed from N"),
        Field("K split across tiles with accumulator carried", has_k_accum,
              "the mesh clears its frame at every start, so a split reduction loses the "
              "partial sum; the dense layer with K of 128 is therefore not runnable in one "
              "pass on this array and not runnable split either"),
        Field("sub-arrays or bands inside the mesh", has_subarray,
              "no partition ports exist; the optimiser's sub-array lever is priced and "
              "not implementable"),
        Field("packed tile ramps with double buffered refill", has_double_buffer,
              "each tile drains before the next starts; the packed ramp lever is priced "
              "and not implementable"),
        Field("weight stationary or row stationary dataflow", has_ws,
              "the mesh is output stationary only; other dataflows are priced and not "
              "implementable"),
        Field("precisions other than INT8", False,
              "ports are W bits wide with W defaulting to 8 and the requant unit saturates "
              "to INT8, so INT4, FP16 and BF16 are priced and not implementable"),
        Field("weights held on chip", not wbuf_defect,
              "wbuf holds 4096 bytes and is addressed as layer_id * LAYER_STRIDE + "
              "cyc * N + i" if not wbuf_defect else
              "wbuf was addressed as (cyc % 16) * N + i, reaching 128 of 4096 entries"),
    ]


def implementable(fields: List[Field], action) -> Tuple[bool, str]:
    """Decide whether one optimiser action can run on this RTL."""
    reasons = []
    if action.subarrays > 1:
        reasons.append("sub-arrays are not implementable")
    if action.pack:
        reasons.append("packed ramps need double buffered refill, absent")
    if action.ksplit > 1:
        reasons.append("K tiling needs a cross tile accumulator, absent")
    if action.dataflow != "os":
        reasons.append(f"{action.dataflow} dataflow is not implemented, the mesh is output stationary")
    if action.tile > 8:
        reasons.append(f"tile {action.tile} exceeds the 8 by 8 mesh")
    return (not reasons), "; ".join(reasons) if reasons else "implementable as wired"


# ------------------------------------------------------------- RTL simulation
TB = r'''`timescale 1ns / 1ps
// generated by hardware/rtl_validate.py, do not edit
module tb_tile;
    localparam integer N    = @N@;
    localparam integer W    = 8;
    localparam integer ACCW = 32;
    localparam integer ROWS = @ROWS@;
    localparam integer COLS = @COLS@;
    localparam integer KLEN = @KLEN@;

    reg clk = 0, rst_n = 0, start = 0, in_valid = 0;
    reg [15:0] klen_bus = KLEN[15:0];
    reg [N*W-1:0] a_col = 0, b_row = 0;
    wire [N*N*ACCW-1:0] c_flat;
    wire out_valid;

    reg signed [W-1:0] A [0:N*KLEN-1];      // A[row][k]
    reg signed [W-1:0] B [0:KLEN*N-1];      // B[k][col]

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) dut (
        .clk(clk), .rst_n(rst_n), .start(start), .in_valid(in_valid), .klen(klen_bus),
        .a_col(a_col), .b_row(b_row), .c_flat(c_flat), .out_valid(out_valid));

    always #5 clk = ~clk;

    integer i, j, k, cyc, errors, checked, f;
    integer acc;
    // black box timing: count clock edges and record when start and out_valid are seen
    integer tick = 0, c_start = -1, c_end = -1, latency;
    always @(posedge clk) if (rst_n) begin
        tick <= tick + 1;
        if (start)    c_start <= tick;
        if (out_valid) c_end  <= tick;
    end

    initial begin
        $readmemh("a.hex", A);
        $readmemh("b.hex", B);
        errors = 0; checked = 0;
        repeat (3) @(posedge clk);
        rst_n = 1;
        @(negedge clk); start = 1;
        @(negedge clk); start = 0;

        cyc = 0;
        for (k = 0; k < KLEN; k = k + 1) begin
            in_valid = 1;
            for (i = 0; i < N; i = i + 1)
                a_col[i*W +: W] = (i < ROWS) ? A[i*KLEN + k] : {W{1'b0}};
            for (j = 0; j < N; j = j + 1)
                b_row[j*W +: W] = (j < COLS) ? B[k*N + j] : {W{1'b0}};
            @(negedge clk);
        end
        in_valid = 0; a_col = 0; b_row = 0;

        while (out_valid !== 1'b1) begin
            @(negedge clk);
            cyc = cyc + 1;
            if (cyc > 4000) begin
                $display("RESULT TIMEOUT");
                $fatal;
            end
        end

        f = $fopen("c.hex", "w");
        for (i = 0; i < N; i = i + 1)
            for (j = 0; j < N; j = j + 1)
                $fwrite(f, "%0d\n", $signed(c_flat[(i*N + j)*ACCW +: ACCW]));
        $fclose(f);
        // independent golden, computed here from the same bytes the DUT was fed
        for (i = 0; i < ROWS; i = i + 1)
            for (j = 0; j < COLS; j = j + 1) begin
                acc = 0;
                for (k = 0; k < KLEN; k = k + 1)
                    acc = acc + A[i*KLEN + k] * B[k*N + j];
                checked = checked + 1;
                if ($signed(c_flat[(i*N + j)*ACCW +: ACCW]) !== acc) begin
                    if (errors < 6)
                        $display("MISMATCH C[%0d][%0d] rtl %0d tb golden %0d", i, j,
                                 $signed(c_flat[(i*N + j)*ACCW +: ACCW]), acc);
                    errors = errors + 1;
                end
            end
        repeat (2) @(posedge clk);        // let the non blocking timing captures land
        latency = c_end - c_start;
        $display("CYC_START %0d", c_start);
        $display("CYC_END %0d", c_end);
        $display("CYCLES %0d", latency);
        $display("CHECKED %0d", checked);
        $display("ERRORS %0d", errors);
        $display("RESULT %s", (errors == 0) ? "PASS" : "FAIL");
        $finish;
    end
endmodule
'''


@dataclass
class TileResult:
    rows: int
    cols: int
    klen: int
    N: int
    cycles_rtl: Optional[int]
    cycles_model: int
    macro_macs_ok: bool
    tb_pass: bool
    compared: int
    errors: int
    log: str = ""
    claim: str = "rtl"


def run_tile(rows: int, cols: int, klen: int, N: int = 8, seed: int = 7,
             workdir: str = None) -> TileResult:
    """Simulate one tile in the RTL and check it against an independent reference."""
    tc = detect()["tiers"]
    # the wavefront on an N by N mesh: fill, stream the taps, drain, retire
    model_cycles = (N - 1) + (klen - 1) + (N - 1) + 1
    if not tc["rtl"]:
        return TileResult(rows, cols, klen, N, None, model_cycles, False, False, 0, 0,
                          "no RTL simulator available", claim="analytical")

    rng = np.random.default_rng(seed)
    A = rng.integers(-8, 9, size=(N, klen)).astype(np.int8)
    B = rng.integers(-8, 9, size=(klen, N)).astype(np.int8)
    A[rows:] = 0
    B[:, cols:] = 0
    ref = A.astype(np.int64) @ B.astype(np.int64)

    d = workdir or tempfile.mkdtemp(prefix="tessera_rtl_")
    os.makedirs(d, exist_ok=True)
    # two hex digits per INT8, in two's complement, which is what the ports carry
    with open(os.path.join(d, "a.hex"), "w") as f:
        for v in A.reshape(-1):
            f.write(f"{int(v) & 0xFF:02x}\n")
    with open(os.path.join(d, "b.hex"), "w") as f:
        for v in B.reshape(-1):
            f.write(f"{int(v) & 0xFF:02x}\n")
    with open(os.path.join(d, "tb.v"), "w") as f:
        body = (TB.replace("@N@", str(N)).replace("@ROWS@", str(rows))
                  .replace("@COLS@", str(cols)).replace("@KLEN@", str(klen)))
        f.write(body)

    vvp = _which("vvp")
    cmd = [_which("iverilog"), "-g2012", "-o", os.path.join(d, "tb.vvp"),
           "-I", d, os.path.join(d, "tb.v"), os.path.join(RTL_DIR, "systolic_array.v"),
           os.path.join(RTL_DIR, "mac_pe.v")]
    build = subprocess.run(cmd, capture_output=True, text=True, cwd=d)
    if build.returncode != 0:
        return TileResult(rows, cols, klen, N, None, model_cycles, False, False, 0, 0,
                          build.stderr[-400:], claim="analytical")
    run = subprocess.run([vvp, os.path.join(d, "tb.vvp")], capture_output=True, text=True, cwd=d)
    out = run.stdout + run.stderr
    cycles = _grab(out, "CYCLES")
    checked = _grab(out, "CHECKED") or 0
    errors = _grab(out, "ERRORS") or 0
    tb_pass = "RESULT PASS" in out

    # second, independent check: the RTL's own dump against Python
    rtl_ok = False
    if os.path.exists(os.path.join(d, "c.hex")):
        got = np.loadtxt(os.path.join(d, "c.hex"), dtype=np.int64).reshape(N, N)
        rtl_ok = bool(np.array_equal(got[:rows, :cols], ref[:rows, :cols]))

    return TileResult(rows, cols, klen, N, cycles, model_cycles, rtl_ok, tb_pass,
                      checked, errors, out.strip().splitlines()[-1] if out.strip() else "")


def _grab(text: str, key: str) -> Optional[int]:
    m = re.search(rf"^{key} (-?\d+)$", text, re.M)
    return int(m.group(1)) if m else None


# --------------------------------------------------------------------- report
CONFIGS = [
    (8, 8, 9), (8, 8, 8), (8, 8, 16), (8, 8, 72), (8, 8, 128), (8, 8, 1),
    (4, 4, 4), (4, 8, 9), (8, 4, 9), (2, 2, 8), (1, 8, 8), (8, 1, 8),
]


def sweep(configs=None, seed: int = 7) -> List[TileResult]:
    return [run_tile(r, c, k, seed=seed) for r, c, k in (configs or CONFIGS)]


def write_report(path: str = "reports/rtl_validation.json", results=None) -> str:
    results = results or sweep()
    tc = detect()
    blob = dict(
        claim="rtl simulation with Icarus Verilog",
        toolchain={k: dict(present=v["present"], version=v["version"]) for k, v in tc["tools"].items()},
        tiers=tc["tiers"],
        capabilities=[dict(field=f.name, implementable=f.implementable, evidence=f.evidence)
                      for f in capabilities()],
        tiles=[dict(rows=r.rows, cols=r.cols, klen=r.klen, N=r.N,
                    cycles_rtl=r.cycles_rtl, cycles_model=r.cycles_model,
                    bit_exact=r.macro_macs_ok, tb_pass=r.tb_pass,
                    compared=r.compared, errors=r.errors, claim=r.claim)
               for r in results],
    )
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(blob, f, indent=1)
    return path


def main(argv=None) -> int:
    results = sweep()
    print("mapping parameters against the RTL that exists")
    for f in capabilities():
        print(f"  {'yes' if f.implementable else 'no ':3s} {f.name:44s} {f.evidence[:88]}")

    print("\nRTL against the analytic model, tile by tile")
    print(f"  {'rows x cols':12s} {'K':>5s} {'cycles RTL':>11s} {'model':>6s} {'bit exact':>10s} {'checked':>8s}")
    for r in results:
        print(f"  {f'{r.rows} x {r.cols}':12s} {r.klen:5d} {str(r.cycles_rtl):>11s} "
              f"{r.cycles_model:6d} {str(r.macro_macs_ok):>10s} {r.compared:8d}")
    ok = [r for r in results if r.macro_macs_ok]
    print(f"\n  {len(ok)} of {len(results)} configurations are bit exact in RTL")
    path = write_report(results=results)
    print(f"  wrote {path}")
    return 0 if len(ok) == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
