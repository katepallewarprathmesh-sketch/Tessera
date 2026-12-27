#!/usr/bin/env python3
"""Phase 12: pipeline the systolic mesh, then measure what it actually bought.

The mesh is the binding block at an estimated 128.1 MHz because every processing element
multiplies and accumulates inside one clock. Phase 12 gives the multiplier its own stage, so
the accumulator path is a 32-bit add instead of a multiply feeding an add.

What this script does, in order:

  1. equivalence at the mesh level, from chip/tb/tb_mesh_pipe.v: two meshes, one flat and one
     pipelined, driven with identical random operands over 400 tiles with tap counts from 1
     to 23, comparing all 64 accumulators after every tile
  2. the whole network twice over the held-out set, PIPE = 0 and PIPE = 1, checked layer by
     layer against the integer reference
  3. synthesis and this project's Liberty timing pass on systolic_array in both builds, so
     the frequency claim comes from the same tool that made the original one
  4. the cost: added latency per tile, added cycles for a batch, added area

The predicted gain is around 1.8x. The gain reported is whatever step 3 measures, and if it
is smaller that is what goes in the report.

    python3 hardware/phase12_pipeline.py --images 400
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Dict, List

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import hardware.rtl_network as H          # noqa: E402
import hardware.sta as S                  # noqa: E402
import chip.model.net_int_ref as R        # noqa: E402
from hardware.phase9_timing import area_of, fmax_at, synthesise   # noqa: E402

BASE = dict(BANKED=1, DBUF=1, BANKS=16, WRES=1, SRAM=1)
MESH_FILES = ["chip/rtl/mac_pe.v", "chip/rtl/systolic_array.v"]
PERIOD_NS = 4.0


def mesh_equivalence() -> Dict[str, object]:
    """The focused testbench: does the pipeline change the arithmetic or the timing?"""
    iverilog = H._which("iverilog")
    vvp = H._which("vvp")
    if not iverilog or not vvp:
        return dict(ok=False, reason="no Icarus Verilog here")
    wd = os.path.join(ROOT, "build", "phase12")
    os.makedirs(wd, exist_ok=True)
    vvp_out = os.path.join(wd, "mesh_pipe.vvp")
    cmd = [iverilog, "-g2012", "-o", vvp_out,
           os.path.join(ROOT, "chip/tb/tb_mesh_pipe.v")] + \
          [os.path.join(ROOT, f) for f in MESH_FILES]
    b = subprocess.run(cmd, capture_output=True, text=True)
    if b.returncode != 0:
        return dict(ok=False, reason="compile failed", log=b.stderr[-600:])
    r = subprocess.run([vvp, vvp_out], capture_output=True, text=True)
    out = r.stdout + r.stderr
    line = next((ln for ln in out.splitlines() if ln.startswith("MESH_PIPE")), "no verdict")
    return dict(ok=line.startswith("MESH_PIPE PASS"), verdict=line)


def run_network(c, q, params, X, y, idx, pipe: int) -> Dict[str, object]:
    """One configuration over the held-out set, layer by layer against the reference."""
    cycles: List[int] = []
    layers = [0, 0, 0]
    exact = dict(conv1=0, conv2=0, logits=0)
    correct = 0
    n_img = 0
    batches = [idx[i:i + 8] for i in range(0, len(idx), 8)]
    t0 = time.time()
    for batch in batches:
        if len(batch) < 8:
            break
        work = tempfile.mkdtemp(prefix="p12net_")
        try:
            H.build_inputs(R, X[batch], q, params, work)
            res = H.run_rtl(work, params={**BASE, "PIPE": pipe})
            if not res.get("ok"):
                return dict(ok=False, reason=res.get("reason"))
            cmp = H.compare(res["a_dump"], res["lo_dump"],
                            R.int_forward(X[batch], q, c, params), n=8)
            st = res["stats"]
            cycles.append(int(st["cycles"]))
            layers[0] += int(st["layer0_cycles"])
            layers[1] += int(st["layer1_cycles"])
            layers[2] += int(st["layer2_cycles"])
            exact["conv1"] += int(bool(cmp["conv1_exact"]))
            exact["conv2"] += int(bool(cmp["conv2_exact"]))
            exact["logits"] += int(bool(cmp["logits_exact"]))
            correct += int(np.sum(np.array(cmp["rtl_argmax"]) == y[batch]))
            n_img += 8
        finally:
            import shutil
            shutil.rmtree(work, ignore_errors=True)
    nb = len(cycles)
    return dict(ok=True, images=n_img, batches=nb,
                cycles_mean=float(np.mean(cycles)) if cycles else 0.0,
                cycles_total=int(np.sum(cycles)),
                layer_cycles=[round(layers[i] / nb, 1) for i in range(3)] if nb else [],
                bit_exact=all(v == nb for v in exact.values()),
                exact_batches=exact,
                accuracy=round(100.0 * correct / n_img, 2) if n_img else 0.0,
                incorrect=n_img - correct,
                wall_s=round(time.time() - t0, 1))


def head_copy(dest: str) -> List[str]:
    """The mesh RTL as it was committed before phase 12, so the baseline is the real one.

    Editing mac_pe.v at all -- even to add a parameter that defaults to the old behaviour --
    moves a synthesis mapping by a few hundred cells, so the honest "before" is the text that
    was actually shipped, not the same file with PIPE = 0.
    """
    os.makedirs(dest, exist_ok=True)
    paths = []
    for f in MESH_FILES:
        rel = os.path.relpath(os.path.join(ROOT, f), ROOT)
        r = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT,
                           capture_output=True, text=True)
        if r.returncode != 0:
            return []
        target = os.path.join(dest, os.path.basename(f))
        open(target, "w").write(r.stdout)
        paths.append(target)
    return paths


def mesh_timing(lib) -> Dict[str, object]:
    """Synthesis plus the Liberty pass on both builds of the mesh, plus the shipped baseline."""
    out = {}
    head = head_copy(os.path.join(ROOT, "build", "phase12", "head", "src"))
    if head:
        path, info = synthesise("systolic_array", head, {"N": 8},
                                os.path.join(ROOT, "build", "phase12", "mesh_head"), delay_ps=None)
        if path is not None:
            nl = S.Netlist(path, top="systolic_array")
            t = fmax_at(nl, lib, PERIOD_NS)
            out["head"] = dict(cells=len(nl.cells), area_um2=round(area_of(nl, lib), 1),
                               fmax_mhz=t["fmax_mhz_from_slack"],
                               worst_setup_slack_ns=round(t["worst_setup_slack_ns"], 4),
                               max_arrival_ns=round(t["max_arrival_ns"], 4),
                               flops_checked=t["flops_checked"],
                               critical_path=t["critical_path"][-6:],
                               note="the mesh RTL as committed before phase 12")
    for pipe in (0, 1):
        wd = os.path.join(ROOT, "build", "phase12", f"mesh_pipe{pipe}")
        path, info = synthesise("systolic_array", [os.path.join(ROOT, f) for f in MESH_FILES],
                                {"N": 8, "PIPE": pipe}, wd, delay_ps=None)
        if path is None:
            out[f"pipe{pipe}"] = dict(error=str(info)[-300:])
            continue
        nl = S.Netlist(path, top="systolic_array")
        t = fmax_at(nl, lib, PERIOD_NS)
        out[f"pipe{pipe}"] = dict(
            cells=len(nl.cells), area_um2=round(area_of(nl, lib), 1),
            fmax_mhz=t["fmax_mhz_from_slack"],
            worst_setup_slack_ns=round(t["worst_setup_slack_ns"], 4),
            max_arrival_ns=round(t["max_arrival_ns"], 4),
            flops_checked=t["flops_checked"],
            critical_path=t["critical_path"][-6:],
            endpoint=(t.get("endpoint") or {}).get("cell"),
        )
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", type=int, default=400)
    ap.add_argument("--skip-timing", action="store_true")
    ap.add_argument("--skip-network", action="store_true",
                    help="reuse the network results already in the report, they take minutes")
    args = ap.parse_args(argv)

    print("phase 12: pipeline the systolic mesh")
    report: Dict[str, object] = dict(
        phase=12,
        question="does giving the multiplier its own clock raise the mesh's clock without "
                 "changing a single bit of the answer?",
        prediction="about 1.8x, which is a prediction and not a result",
        equivalence=mesh_equivalence(),
        network={},
        timing={},
    )
    print(f"\n1. mesh equivalence: {report['equivalence'].get('verdict', 'unavailable')}")

    c, q = R.load_model()
    params = R.fixed_params(c)
    X, y, _tr, te = R.split()
    n = min(args.images, len(te) // 8 * 8)
    idx = te[:n]
    print(f"\n2. the whole network, {n} held-out images, two builds")
    prev_path = os.path.join(ROOT, "reports/phase12_pipeline.json")
    if args.skip_network and os.path.exists(prev_path):
        report["network"] = json.load(open(prev_path)).get("network", {})
        print("   reused the network results already on disk")
    for pipe in (() if args.skip_network else (0, 1)):
        res = run_network(c, q, params, X, y, idx, pipe)
        report["network"][f"pipe{pipe}"] = res
        if res.get("ok"):
            print(f"   PIPE={pipe}: {res['cycles_mean']:,.0f} cycles a batch, "
                  f"{res['accuracy']:.2f} % ({res['incorrect']} wrong), "
                  f"bit exact {res['bit_exact']}, layers {res['layer_cycles']}")
        else:
            print(f"   PIPE={pipe}: FAILED {res.get('reason')}")

    if not args.skip_timing:
        print("\n3. synthesis and the Liberty timing pass on the mesh, both builds")
        lib = S.LibertyParser().parse()
        report["timing"] = mesh_timing(lib)
        for k, v in report["timing"].items():
            if "error" in v:
                print(f"   {k}: {v['error']}")
                continue
            print(f"   {k}: {v['cells']:,} cells  {v['area_um2']:,.0f} um2  "
                  f"{v['fmax_mhz']:.1f} MHz  slack {v['worst_setup_slack_ns']:+.3f} ns")
        report["assumptions"] = dict(
            clock="ideal: no insertion delay, no skew, no jitter",
            wires="zero delay, no parasitics: optimistic",
            corner="the one typical corner the library is named for",
            tool="hardware/sta.py, this project's Liberty pass: not OpenSTA, not signoff",
        )

    # ---------------------------------------------------------------- summary
    net = report["network"]
    tim = report["timing"]
    ok_net = net.get("pipe0", {}).get("ok") and net.get("pipe1", {}).get("ok")
    if ok_net:
        b0, b1 = net["pipe0"], net["pipe1"]
        extra = b1["cycles_mean"] - b0["cycles_mean"]
        report["cost"] = dict(
            cycles_before=b0["cycles_mean"], cycles_after=b1["cycles_mean"],
            extra_cycles_a_batch=extra,
            extra_cycles_a_digit=round(extra / 8.0, 2),
            extra_latency_per_tile=round(extra / 54.0, 3),
            accuracy_before=b0["accuracy"], accuracy_after=b1["accuracy"],
            bit_exact_after=b1["bit_exact"],
        )
    if tim.get("pipe0") and tim.get("pipe1") and "fmax_mhz" in tim["pipe1"]:
        head = tim.get("head", {})
        report["mapper_sensitivity"] = dict(
            shipped_mhz=head.get("fmax_mhz"),
            same_source_pipe0_mhz=tim["pipe0"]["fmax_mhz"],
            note="the PIPE = 0 branch holds the shipped expression verbatim, yet Yosys plus abc "
                 "map it a few percent differently once it sits inside a generate: the mapper is "
                 "a heuristic over netlist shape. The comparison that means anything is the "
                 "committed text against the new build, and the spread is reported rather than "
                 "picked from.",
        )
        f0 = head.get("fmax_mhz", tim["pipe0"]["fmax_mhz"])
        f1 = tim["pipe1"]["fmax_mhz"]
        report["gain"] = dict(
            fmax_before_mhz=f0, fmax_after_mhz=f1, ratio=round(f1 / f0, 3),
            ratio_vs_same_source=round(tim["pipe1"]["fmax_mhz"] / tim["pipe0"]["fmax_mhz"], 3),
            area_before_um2=head.get("area_um2", tim["pipe0"]["area_um2"]),
            area_after_um2=tim["pipe1"]["area_um2"],
            area_ratio=round(tim["pipe1"]["area_um2"] / head.get("area_um2",
                                                                tim["pipe0"]["area_um2"]), 3),
            cells_before=head.get("cells", tim["pipe0"]["cells"]),
            cells_after=tim["pipe1"]["cells"],
        )
        if ok_net:
            c0, c1 = net["pipe0"]["cycles_mean"], net["pipe1"]["cycles_mean"]
            report["gain"]["us_per_digit_before"] = round((c0 / 8.0) / (f0 * 1e6) * 1e6, 3)
            report["gain"]["us_per_digit_after"] = round((c1 / 8.0) / (f1 * 1e6) * 1e6, 3)
            report["gain"]["digits_per_s_before"] = round(f0 * 1e6 / (c0 / 8.0), 0)
            report["gain"]["digits_per_s_after"] = round(f1 * 1e6 / (c1 / 8.0), 0)

    # ------------------------------------------------------- system level
    # A faster mesh does not make a faster chip if something else is now the slowest
    # block. Phase 9 measured bank_buf_sram at 122.8 MHz with the same pass, so that is
    # the ceiling for both builds until the buffer changes too.
    buf_path = os.path.join(ROOT, "reports/phase9_timing.json")
    if tim.get("pipe0") and os.path.exists(buf_path):
        try:
            p9 = json.load(open(buf_path))["designs"]
            buf_mhz = p9["bank_buf_sram"]["mappings"]["area"]["fmax_mhz"]
            # The "before" mesh is the committed text, not the same file re-elaborated at
            # PIPE = 0: the mapper moves a few percent depending on the netlist shape, and the
            # design that was actually clocked at 122.8 MHz was the committed one.
            mesh0 = tim.get("head", tim["pipe0"])["fmax_mhz"]
            mesh1 = tim.get("pipe1", {}).get("fmax_mhz", mesh0)
            sys_before = min(buf_mhz, mesh0)
            sys_after = min(buf_mhz, mesh1)
            report["system"] = dict(
                buffer_mhz=buf_mhz, mesh_before_mhz=mesh0, mesh_after_mhz=mesh1,
                clock_before_mhz=sys_before, clock_after_mhz=sys_after,
                binding_block_before=("bank_buf_sram" if buf_mhz < mesh0 else "systolic_array"),
                binding_block_after=("bank_buf_sram" if buf_mhz < mesh1 else "systolic_array"),
                note="the design is clocked by its slowest block, and phase 12 did not touch "
                     "that block",
            )
            if ok_net:
                c0, c1 = net["pipe0"]["cycles_mean"], net["pipe1"]["cycles_mean"]
                report["system"]["us_per_digit_before"] = round((c0 / 8.0) / (sys_before * 1e6) * 1e6, 3)
                report["system"]["us_per_digit_after"] = round((c1 / 8.0) / (sys_after * 1e6) * 1e6, 3)
                report["system"]["verdict"] = (
                    "no end to end gain: the mesh stopped being the binding block, so the extra "
                    "1.6 % of cycles is paid and the frequency ceiling does not move"
                    if sys_after <= sys_before else "the design clock rises with the mesh")
        except (KeyError, TypeError):
            pass

    out = os.path.join(ROOT, "reports/phase12_pipeline.json")
    json.dump(report, open(out, "w"), indent=1)
    print(f"\nwrote {os.path.relpath(out, ROOT)}")
    if "system" in report:
        sy = report["system"]
        print(f"  design clock {sy['clock_before_mhz']:.1f} -> {sy['clock_after_mhz']:.1f} MHz, "
              f"binding block after: {sy['binding_block_after']}")
        if "verdict" in sy:
            print(f"  {sy['verdict']}")
    if "gain" in report:
        g = report["gain"]
        print(f"  {g['fmax_before_mhz']:.1f} -> {g['fmax_after_mhz']:.1f} MHz "
              f"({g['ratio']:.2f}x, predicted 1.8x)")
        if "us_per_digit_after" in g:
            print(f"  {g['us_per_digit_before']:.3f} -> {g['us_per_digit_after']:.3f} us a digit, "
                  f"{g['digits_per_s_before']:,.0f} -> {g['digits_per_s_after']:,.0f} digits/s")
    print("  the frequency is this project's Liberty estimate: ideal clock, zero wire delay")
    return 0


if __name__ == "__main__":
    sys.exit(main())
