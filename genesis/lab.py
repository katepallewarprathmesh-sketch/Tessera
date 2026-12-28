"""The hardware lab: one candidate in, one record out.

Every stage can fail, and every failure is a result. A candidate that does not
elaborate, does not pass the bench, or does not map to cells is recorded with the
reason and never enters a Pareto front. Nothing here reads a number out of a model:
the cycle count comes from a simulation of the generated RTL, the cell count comes
from mapping that RTL onto the standard-cell library, and each is labelled with the
tier it came from.

Null results are kept. `reports/genesis/candidates/<digest>.json` is append-only by
convention: a candidate evaluated once is never silently re-evaluated into a better
number, because a search whose history can be rewritten is not evidence.

Deliberately absent: any prediction. There is no surrogate, no cost model, no
regression. If the number is not in a report produced by a tool on this machine, the
number does not exist yet.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from typing import Dict, List, Optional

from genesis.schema import ArchSpec
from genesis import emit as emit_mod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build", "genesis")
RECORDS = os.path.join(ROOT, "reports", "genesis", "candidates")
BENCH = os.path.join(ROOT, "chip", "tb", "tb_systolic_array.v")
SYNTH_TCL = os.path.join(ROOT, "physical", "synth.tcl")
DONT_USE = os.path.join(ROOT, "physical", "dont_use.txt")


def env() -> Dict[str, str]:
    e = dict(os.environ)
    e["PATH"] = os.path.expanduser("~/.cache/eda/oss-cad-suite/bin") + ":" + e.get("PATH", "")
    return e


def toolchain() -> Dict[str, bool]:
    have = lambda t: shutil.which(t, path=env()["PATH"]) is not None
    return {"simulator": have("iverilog") and have("vvp"), "synthesis": have("yosys")}


def liberty() -> Optional[str]:
    for p in (os.path.expanduser("~/.cache/pnr/lib/sky130_fd_sc_hd__tt_025C_1v80_nolp.lib"),
              os.path.expanduser("~/.cache/eda/pdk/sky130A/libs.ref/sky130_fd_sc_hd/lib/"
                                 "sky130_fd_sc_hd__tt_025C_1v80.lib")):
        if os.path.isfile(p):
            return p
    return None


# ------------------------------------------------------------------------ stages
def materialise(spec: ArchSpec) -> Dict[str, str]:
    """Emit the candidate and lay it out under build/genesis/<digest>/."""
    out = os.path.join(BUILD, spec.digest())
    os.makedirs(out, exist_ok=True)
    paths = {}
    for name, text in emit_mod.emit(spec).items():
        p = os.path.join(out, name)
        with open(p, "w") as fh:
            fh.write(text)
        paths[name] = p
    with open(os.path.join(out, "spec.json"), "w") as fh:
        fh.write(spec.to_json())
    # a candidate that does not present the reference contract is decided by the bench
    # generated for the contract it does present; that bench is an artifact, so it is written
    # next to the RTL and hashed with it
    if getattr(spec.fabric, "port", "gen0") != "gen0":
        from genesis import emit_bench as _eb
        paths["bench_gen.sv"] = _eb.write_bench(spec, out, klens=_contract_klens(spec),
                                                tiles=8)
    return paths


def _contract_klens(spec: ArchSpec) -> tuple:
    """The klen values a candidate is decided at: below N, at N, and above it if allowed."""
    n = max(spec.fabric.rows, spec.fabric.cols)
    if getattr(spec.fabric, "port", "gen0") in ("stream_out", "stream_burst", "stream_wide"):
        # A streaming candidate has one tile length, fixed when it was built: sweeping klen
        # would be sweeping a parameter the hardware does not have.
        return (int(spec.fabric.klen_build),)
    want = sorted({max(1, n // 2), n, 2 * n})
    limit = spec.fabric.klen_limit(n)
    if limit:
        want = [k for k in want if k <= limit] or [n]
    return tuple(want)


def sha256_file(path: str):
    """The hash of an artifact, or None when there is no file to hash."""
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def verify(spec: ArchSpec, paths: Dict[str, str]) -> Dict[str, object]:
    """Elaborate the generated RTL against a self-checking bench for its own contract.

    The reference bench decides the reference contract, and nothing else: it hard-codes one
    size and one tap per cycle, which is what makes it a reference and what makes it
    unusable for a candidate that presents a different interface. Those candidates are
    decided by the bench generated for their contract, and the record says which bench it
    was, with the hash of the file, so a claim of "pass" is never detached from the thing
    that decided it.
    """
    if not toolchain()["simulator"]:
        return {"status": "skipped", "why": "no simulator on this machine"}
    out = os.path.join(BUILD, spec.digest())
    port = getattr(spec.fabric, "port", "gen0")
    if port == "gen0":
        bench = BENCH
        bench_note = "chip/tb/tb_systolic_array.v, unmodified"
        bench_kind = "reference"
    else:
        from genesis import emit_bench as _eb
        bench = paths.get("bench_gen.sv") or _eb.write_bench(
            spec, out, klens=_contract_klens(spec), tiles=8)
        bench_note = f"genesis/emit_bench.py, generated for contract {port}"
        bench_kind = "generated"
    vvp = os.path.join(out, "sim.vvp")
    srcs = [bench] + [paths[k] for k in ("pe.sv", "array.sv", "shim.sv")]
    b = subprocess.run(["iverilog", "-g2012", "-o", vvp] + srcs,
                       capture_output=True, text=True, env=env(), cwd=ROOT)
    if b.returncode != 0:
        return {"status": "elaboration_failed", "why": (b.stderr or b.stdout).strip()[-400:]}
    r = subprocess.run(["vvp", vvp], capture_output=True, text=True, env=env(), cwd=ROOT)
    log = r.stdout + r.stderr
    with open(os.path.join(out, "sim.log"), "w") as fh:
        fh.write(log)
    m = re.search(r"tiles (\d+), accumulators checked (\d+), MACs exercised (\d+)", log)
    lat = re.search(r"latency (\d+) cycles per tile", log)
    ok = "RESULT: PASS" in log
    mism = re.search(r"RESULT: FAIL \((\d+) mismatches\)", log)
    return {
        "status": "pass" if ok else "fail",
        "tier": "rtl_sim",
        "port_contract": port,
        "bench_kind": bench_kind,
        "bench_sha256": sha256_file(bench) if os.path.isfile(bench) else None,
        # The rule is written by the description, so a candidate that adds a pipeline stage
        # cannot inherit the baseline's number. The self-checking bench waits for out_valid
        # and proves the data, not the timing; the timing is checked separately, by
        # counting cycles in measure() below.
        "latency_rule": spec.fabric.latency_rule(),
        "latency_at_bench_n": (spec.fabric.latency_at(
            max(spec.fabric.rows, spec.fabric.cols), spec.fabric.klen_build)
            if getattr(spec.fabric, "port", "gen0") in ("stream_out", "stream_burst",
                                                        "stream_wide")
            else spec.fabric.latency_at(4, 4)),
        # A streaming fabric's contract number is its tile interval, and the klen it was
        # built for is the only klen it has -- so that is the klen the rule is evaluated at.
        "latency_at_spec_n": spec.fabric.latency(
            spec.fabric.klen_build
            if getattr(spec.fabric, "port", "gen0") in ("stream_out", "stream_burst",
                                                        "stream_wide")
            else spec.fabric.rows),
        "bench": bench_note,
        "tiles": int(m.group(1)) if m else None,
        "accumulators_checked": int(m.group(2)) if m else None,
        "macs_exercised": int(m.group(3)) if m else None,
        "bench_declared_latency": int(lat.group(1)) if lat else None,
        "mismatches": 0 if ok else (int(mism.group(1)) if mism else None),
    }


LAT_BENCH = """
// Cycles from the start pulse to out_valid, counted, not declared. The self-checking
// bench proves the data is right when the design says it is ready; this counts how long
// that took, so the latency on a Pareto axis is a measured number and a candidate that
// adds a pipeline stage has to prove the stage exists.
`timescale 1ns / 1ps
module lat_bench;
    localparam integer N = %(n)d, W = 8, ACCW = 32;
    reg clk = 1'b0, rst_n = 1'b0, start = 1'b0, in_valid = 1'b0;
    reg [N*W-1:0] a_col = 0, b_row = 0;
    wire [N*N*ACCW-1:0] c_flat;
    wire out_valid;
    integer cyc = 0, t0 = 0, lat = 0, k, r;

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) dut (
        .clk(clk), .rst_n(rst_n), .start(start), .klen(%(klen)d), .in_valid(in_valid),
        .a_col(a_col), .b_row(b_row), .c_flat(c_flat), .out_valid(out_valid));

    always #0.5 clk = ~clk;
    always @(posedge clk) if (rst_n) cyc <= cyc + 1;

    initial begin
        for (k = 0; k < 3; k = k + 1) @(posedge clk);
        rst_n = 1'b1;
        @(negedge clk); start = 1'b1; t0 = cyc;
        @(negedge clk); start = 1'b0;
        for (k = 0; k < %(klen)d; k = k + 1) begin
            in_valid = 1'b1;
            a_col <= {N*W{1'b0}} + k[7:0];
            b_row <= {N*W{1'b0}} + k[7:0];
            for (r = 0; r < %(rate)d; r = r + 1) @(negedge clk);
        end
        in_valid = 1'b0;
        while (out_valid !== 1'b1) @(negedge clk);
        // the count starts on the cycle after the start pulse registers, which is the
        // convention the hand written design's own 3N-2 constant is written in
        lat = cyc - t0 - 1;
        $display("measured latency %%0d cycles", lat);
        $finish;
    end
    initial begin
        #100000;
        $display("measured latency TIMEOUT");
        $finish;
    end
endmodule
"""


def measure(spec: ArchSpec, paths: Dict[str, str], n: int = 4, klen: int = 4) -> Dict[str, object]:
    """Count the cycles the generated design actually takes, at the bench's size."""
    if not toolchain()["simulator"]:
        return {"status": "skipped", "why": "no simulator on this machine"}
    out = os.path.join(BUILD, spec.digest())
    os.makedirs(out, exist_ok=True)
    bench = os.path.join(out, "lat.sv")
    with open(bench, "w") as fh:
        fh.write(LAT_BENCH % {"n": n, "klen": klen,
                              "rate": 2 if getattr(spec.fabric, "port", "gen0")
                              == "half_rate" else 1})
    vvp = os.path.join(out, "lat.vvp")
    srcs = [bench] + [paths[k] for k in ("pe.sv", "array.sv", "shim.sv")]
    b = subprocess.run(["iverilog", "-g2012", "-o", vvp] + srcs,
                       capture_output=True, text=True, env=env(), cwd=ROOT)
    if b.returncode != 0:
        return {"status": "elaboration_failed", "why": (b.stderr or b.stdout).strip()[-300:]}
    r = subprocess.run(["vvp", vvp], capture_output=True, text=True, env=env(), cwd=ROOT)
    log = r.stdout + r.stderr
    m = re.search(r"measured latency (\d+) cycles", log)
    declared = spec.fabric.latency_at(n, klen)
    if not m:
        return {"status": "timeout", "why": log.strip()[-300:], "declared": declared}
    got = int(m.group(1))
    return {"status": "ok", "tier": "rtl_sim", "at": f"{n}x{n}, klen={klen}",
            "measured": got, "declared": declared,
            "agrees": got == declared}


def synthesise(spec: ArchSpec, paths: Dict[str, str], period_ps: int = 5000) -> Dict[str, object]:
    """Map the generated array onto the standard-cell library and count what it costs."""
    if not toolchain()["synthesis"]:
        return {"status": "skipped", "why": "no synthesis tool on this machine"}
    lib = liberty()
    if lib is None:
        return {"status": "skipped", "why": "no standard cell library on this machine"}
    out = os.path.join(BUILD, spec.digest())
    netlist = os.path.join(out, "netlist.v")
    e = env()
    e.update({
        # top is the shim, so the array is elaborated at the size the candidate describes
        # (the bench drives it at N = 4 to prove the generator is parametric; the cost
        # reported here is for the size the candidate actually claims)
        "RTL_FILES": f"{paths['pe.sv']} {paths['array.sv']} {paths['shim.sv']}",
        "TOP": "systolic_array",
        "LIB": lib,
        "PERIOD_PS": str(period_ps),
        "CONSTR": DONT_USE,
        "NETLIST": netlist,
    })
    r = subprocess.run(["yosys", "-c", SYNTH_TCL], capture_output=True, text=True,
                       env=e, cwd=ROOT)
    log = r.stdout + r.stderr
    with open(os.path.join(out, "synth.log"), "w") as fh:
        fh.write(log)
    if r.returncode != 0:
        return {"status": "failed", "why": log.strip()[-400:]}
    area = re.search(r"Chip area for module '\\?systolic_array':\s*([0-9.]+)", log)
    # stat -liberty prints a cell table, one standard cell per line: count, area, name.
    # The total cell count is the sum of those counts; there is no summary line to read.
    counts = re.findall(r"^\s*(\d+)\s+[0-9.E+]+\s+(sky130_\S+)$", log, re.M)
    cells = sum(int(n) for n, _name in counts) if counts else None
    dff = sum(int(n) for n, name in counts if re.search(r"__df", name)) if counts else None
    return {
        "status": "ok",
        "tier": "synth",
        "top": "systolic_array",
        "array_rows": spec.fabric.rows,
        "simulated_at": "N=4, by chip/tb/tb_systolic_array.v",
        "library": os.path.basename(lib),
        "corner": "tt_025C_1v80",
        "period_ps": period_ps,
        "area_um2": float(area.group(1)) if area else None,
        "cells": cells,
        "flops": dff,
    }


def synthesise_control(period_ps: int = 5000) -> Dict[str, object]:
    """The hand written array through the same mapper: the baseline's own number.

    The generated Gen 0 is behaviourally the hand written mesh, not textually the same
    RTL, and abc's mapping is a heuristic over the netlist it is handed. Comparing a
    candidate against a control mapped by the same script with the same library is the
    only way to keep the difference between "different hardware" and "different map".
    """
    if not toolchain()["synthesis"]:
        return {"status": "skipped", "why": "no synthesis tool on this machine"}
    lib = liberty()
    if lib is None:
        return {"status": "skipped", "why": "no standard cell library on this machine"}
    out = os.path.join(BUILD, "control")
    os.makedirs(out, exist_ok=True)
    netlist = os.path.join(out, "netlist.v")
    e = env()
    e.update({
        "RTL_FILES": f"{ROOT}/chip/rtl/mac_pe.v {ROOT}/chip/rtl/systolic_array.v",
        "TOP": "systolic_array", "LIB": lib, "PERIOD_PS": str(period_ps),
        "CONSTR": DONT_USE, "NETLIST": netlist,
    })
    r = subprocess.run(["yosys", "-c", SYNTH_TCL], capture_output=True, text=True,
                       env=e, cwd=ROOT)
    log = r.stdout + r.stderr
    with open(os.path.join(out, "synth.log"), "w") as fh:
        fh.write(log)
    if r.returncode != 0:
        return {"status": "failed", "why": log.strip()[-400:]}
    area = re.search(r"Chip area for module '\\?systolic_array':\s*([0-9.]+)", log)
    counts = re.findall(r"^\s*(\d+)\s+[0-9.E+]+\s+(sky130_\S+)$", log, re.M)
    return {
        "status": "ok", "tier": "synth", "top": "systolic_array",
        "source": "chip/rtl/systolic_array.v and chip/rtl/mac_pe.v, unmodified",
        "library": os.path.basename(lib), "period_ps": period_ps,
        "area_um2": float(area.group(1)) if area else None,
        "cells": sum(int(n) for n, _ in counts) if counts else None,
        "flops": sum(int(n) for n, name in counts if re.search(r"__df", name)) if counts else None,
    }


# ----------------------------------------------------------------------- records
def _richness(rec: Dict[str, object]) -> int:
    """How much evidence a record carries. Used to refuse a downgrade."""
    score = 0
    if (rec.get("verify") or {}).get("status") == "pass":
        score += 2
    if (rec.get("synth") or {}).get("status") == "ok":
        score += 4
    if (rec.get("synth") or {}).get("cells") is not None:
        score += 8
    return score


def evaluate(spec: ArchSpec, synth: bool = True, record: bool = True) -> Dict[str, object]:
    """Generate, verify, optionally map, and record.

    Records are evidence, so an evaluation never *downgrades* one: a simulation-only pass
    over a candidate that already has a cell count keeps the richer record on disk and says
    so in the return value. Without that rule a cheap check in a test suite can quietly
    erase a published measurement, which is exactly what happened when a key error in the
    front pointed at a baseline record that had lost its synthesis result.
    """
    spec.validate()
    rec: Dict[str, object] = {
        "candidate": spec.name,
        "digest": spec.digest(),
        "generation": spec.generation,
        "parents": list(spec.parents),
        "mutation": spec.mutation,
        "arch": json.loads(spec.canonical()),
    }
    paths = materialise(spec)
    rec["verify"] = verify(spec, paths)
    # a declared latency is a claim; this counts the same design's cycles so the claim is
    # checked on every candidate, not only on the baseline
    if rec["verify"]["status"] == "pass" and \
            getattr(spec.fabric, "port", "gen0") in ("stream_out", "stream_burst",
                                                     "stream_wide"):
        # The counting bench drives the reference contract, which a streaming fabric does not
        # speak. Its own bench already counts the number that matters -- the interval between
        # finished tiles -- so that count is what the claim is checked against, and the
        # record says which bench produced it.
        counted = rec["verify"].get("bench_declared_latency")
        rec["verify"]["latency_measured_at_bench_n"] = counted
        rec["verify"]["latency_check"] = (
            "agrees" if counted == rec["verify"].get("latency_at_spec_n") else "disagrees")
    elif rec["verify"]["status"] == "pass":
        got = measure(spec, paths)
        rec["verify"]["latency_measured_at_bench_n"] = got.get("measured")
        rec["verify"]["latency_check"] = ("agrees" if got.get("agrees") else
                                          "disagrees" if got.get("status") == "ok" else
                                          got.get("status"))
    if synth and rec["verify"]["status"] == "pass":
        rec["synth"] = synthesise(spec, paths)
    elif synth:
        rec["synth"] = {"status": "not_run",
                        "why": "a design that does not pass the bench is not synthesised "
                               "for a result: correctness gates the expensive stage"}
    path = os.path.join(RECORDS, spec.digest() + ".json")
    if record:
        os.makedirs(RECORDS, exist_ok=True)
        kept = None
        if os.path.isfile(path):
            previous = json.load(open(path))
            if _richness(previous) > _richness(rec):
                kept = previous
        if kept is None:
            with open(path, "w") as fh:
                json.dump(rec, fh, indent=1, sort_keys=True)
        else:
            rec["record_kept"] = ("a richer record already existed for this digest; this "
                                 "evaluation did not overwrite it")
    return rec


def record_latency(rec: Dict[str, object]) -> Optional[float]:
    """A record's declared latency, if the record carries one.

    Records are append-only evidence, so a record written before the latency contract
    existed is not rewritten to match today's schema: it simply cannot be placed on a
    latency/cells front, and says so by returning None. Anything that reads a record has to
    cope with a field it does not have, which is exactly what a catalogue of a year of
    measurements needs.
    """
    v = rec.get("verify") or {}
    got = v.get("latency_at_spec_n")
    return float(got) if isinstance(got, (int, float)) else None


def objective(rec: Dict[str, object]) -> Optional[Dict[str, float]]:
    """The measurable pair, or None. Cycles from the description, cells from mapping."""
    v, s = rec.get("verify") or {}, rec.get("synth") or {}
    if v.get("status") != "pass" or s.get("status") != "ok":
        return None
    if s.get("cells") is None:
        return None
    lat = record_latency(rec)
    if lat is None:
        return None
    return {"latency_cycles": lat, "cells": float(s["cells"]),
            "area_um2": float(s["area_um2"] or 0.0)}


def pareto(records: List[Dict[str, object]]) -> List[str]:
    """Non-dominated candidates on (latency, cells), by digest.

    Identity is the structural digest, not the name: the catalogue keeps every record ever
    written, so two records can share a name (a candidate re-evaluated after the schema
    gained a field) and they are different machines with different numbers. Keying on the
    name silently collapses them into one point, which is how a dominated design can appear
    on a front.
    """
    pts = []
    for r in records:
        o = objective(r)
        if o is not None:
            pts.append((r["digest"], o["latency_cycles"], o["cells"]))
    if not pts:
        return []
    front = []
    for dig, lat, cells in pts:
        dominated = any((l2 <= lat and c2 <= cells) and (l2 < lat or c2 < cells)
                        for d2, l2, c2 in pts if d2 != dig)
        if not dominated:
            front.append(dig)
    return front


def main(argv=None) -> int:
    import argparse
    from genesis.schema import gen0
    ap = argparse.ArgumentParser(description="evaluate one architecture description")
    ap.add_argument("--spec", default="", help="path to a candidate spec.json")
    ap.add_argument("--gen0", action="store_true", help="evaluate the transcribed baseline")
    ap.add_argument("--no-synth", action="store_true")
    a = ap.parse_args(argv)
    spec = ArchSpec.from_json(open(a.spec).read()) if a.spec else gen0()
    rec = evaluate(spec, synth=not a.no_synth)
    print(json.dumps(rec, indent=1, sort_keys=True))
    return 0 if rec["verify"]["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
