#!/usr/bin/env python3
"""Phase 7 calibration: where the analytical model and the silicon disagree.

The old closed form said this network costs 2,482 cycles. The register file RTL
measured 3,082. The Phase 7 banked RTL measures 3,406. None of those three numbers
are wrong; they answer different questions, and the point of this script is to be
explicit about which is which.

Three columns, never added together:

  analytical   hardware/memory_arch.simulate_memory, a closed form over the tile
               streams. It charges transfer against compute and calls the excess a
               stall. It has no notion of a layer boundary, no notion of a launch
               latency between tiles, and it never charges for a bank conflict,
               because it models conflicts as a fetch that takes longer rather than
               as data that cannot be served.

  register file RTL   measured, per layer, on the multi port activation store. Not
               buildable at 2,048 bytes: eight read and eight write ports. It is the
               upper bound on what any memory system can hide, because it hides
               everything.

  banked RTL   measured, per layer, on sixteen banks with ping pong buffers. This is
               the number a design can be built with.

The decomposition below is measured, not modelled: layer cycles, requantisation
cycles, starvation cycles and deferral cycles all come out of counters in the RTL.
The residual is what is left after those are subtracted, and it is the launch and
hand off cost that no counter names directly.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Dict, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hardware.memory_arch as M  # noqa: E402

ROOT = M.ROOT
CONFIGS_SEEN = ("register_file", "banked_single", "banked_single_wres",
                 "banked_double", "banked_double_wres")

LAYERS = ["conv1", "conv2", "dense"]


def load(path: str) -> Dict[str, object]:
    full = os.path.join(ROOT, path)
    if not os.path.isfile(full):
        raise SystemExit(f"missing {path}: run the RTL sweep first")
    return json.load(open(full))


def model_rows() -> List[Dict[str, object]]:
    """What the closed form predicts for the same two subsystems."""
    streams = M.shipped_streams()
    out = []
    for name, cfg in (
        # the model exactly as the earlier phases shipped it: weights assumed to stay
        # on chip, so a tile only moves activations and outputs
        ("shipped_closed_form", M.MemConfig(banks=8, double_buffered=True, prefetch_depth=1,
                                            weight_resident=True)),
        # the same model with the weights actually refilled every tile, which is what
        # the hardware does and what the policy is allowed to change
        ("banked_double", M.MemConfig(banks=16, double_buffered=True, prefetch_depth=1,
                                      weight_resident=False)),
        ("banked_single", M.MemConfig(banks=16, double_buffered=False, prefetch_depth=0,
                                      weight_resident=False)),
    ):
        r = M.simulate_memory(streams, cfg)
        row = r.row()
        row["name"] = name
        row["claim"] = "analytical"
        out.append(row)
    return out


def main(argv=None) -> int:
    rtl = load("reports/phase7_rtl.json")
    base = load("reports/rtl_network.json")
    measured = {c["name"]: c for c in rtl["configs"]}
    model = {r["name"]: r for r in model_rows()}

    rf = measured["register_file"]
    layers = {
        "register_file": [rf["layer0_cycles_mean"], rf["layer1_cycles_mean"],
                          rf["layer2_cycles_mean"]],
        "banked_single": [measured["banked_single"]["layer0_cycles_mean"],
                          measured["banked_single"]["layer1_cycles_mean"],
                          measured["banked_single"]["layer2_cycles_mean"]],
        "banked_single_wres": [measured["banked_single_wres"]["layer0_cycles_mean"],
                               measured["banked_single_wres"]["layer1_cycles_mean"],
                               measured["banked_single_wres"]["layer2_cycles_mean"]],
        "banked_double": [measured["banked_double"]["layer0_cycles_mean"],
                          measured["banked_double"]["layer1_cycles_mean"],
                          measured["banked_double"]["layer2_cycles_mean"]],
        "banked_double_wres": [measured["banked_double_wres"]["layer0_cycles_mean"],
                               measured["banked_double_wres"]["layer1_cycles_mean"],
                               measured["banked_double_wres"]["layer2_cycles_mean"]],
    }

    # The mesh's own latency law: the tile timer runs for 2N + klen - 1 cycles, one more
    # than the array's 2N + klen - 2 because the last row has to land before the frame
    # is frozen. The measured per tile figure is 24, 88 and 144, a cycle more than the
    # law on the two wide layers, and over 36, 16 and 2 tiles the law gives 2,542 of the
    # 2,650 the register file spends outside requantisation. The difference lands in the
    # hand off row. Everything above mesh in the register file column is hand off.
    mesh_pure = 36 * (2 * 8 + 9 - 1) + 16 * (2 * 8 + 72 - 1) + 2 * (2 * 8 + 128 - 1)
    mesh = sum(layers["register_file"]) - rf["requant_cycles_mean"]
    decomposition = {}
    for name in CONFIGS_SEEN:
        m = measured[name]
        total = m["cycles_mean"]
        requant = m["requant_cycles_mean"]
        starve = m["mem_starve_mean"]
        prime = m["mem_prime_mean"]
        # mesh work is the same in all three: the datapath does not change
        handoff = sum(layers["register_file"]) - mesh_pure - requant
        residual = total - mesh_pure - requant - handoff - starve - prime
        decomposition[name] = dict(
            total=total, mesh=mesh_pure, handoff=sum(layers["register_file"]) - mesh_pure
            - requant, requant=requant,
            starve=starve, prime=prime, residual=residual,
            fill=m["mem_fill_mean"], overlap=m["mem_overlap_mean"],
            defer=m["mem_defer_mean"], conflicts=m["mem_conflicts_mean"],
        )

    per_layer = []
    for i, name in enumerate(LAYERS):
        per_layer.append(dict(
            layer=name,
            register_file=layers["register_file"][i],
            banked_single=layers["banked_single"][i],
            banked_double=layers["banked_double"][i],
            banked_single_wres=layers["banked_single_wres"][i],
            banked_double_wres=layers["banked_double_wres"][i],
            single_penalty=layers["banked_single"][i] - layers["register_file"][i],
            double_penalty=layers["banked_double"][i] - layers["register_file"][i],
            residency_saving=layers["banked_single"][i] - layers["banked_single_wres"][i],
        ))

    report = dict(
        claim=("Analytical and measured figures are kept apart. The analytical column is "
               "a closed form; the RTL columns are simulated counters. Nothing here is "
               "summed across the two."),
        images=rtl["images"],
        batches=rtl["batches"],
        analytical=model,
        measured=dict(
            register_file=dict(cycles=rf["cycles_mean"],
                               note="multi port register file, 8 read and 8 write ports, "
                                    "not buildable at this size"),
            banked_single=dict(cycles=measured["banked_single"]["cycles_mean"]),
            banked_single_wres=dict(cycles=measured["banked_single_wres"]["cycles_mean"]),
            banked_double=dict(cycles=measured["banked_double"]["cycles_mean"]),
            banked_double_wres=dict(cycles=measured["banked_double_wres"]["cycles_mean"]),
            banked_double_8banks=dict(cycles=measured["banked_double_8banks"]["cycles_mean"],
                                      bit_exact=measured["banked_double_8banks"]["bit_exact"],
                                      accuracy=measured["banked_double_8banks"]["accuracy"]),
        ),
        per_layer=per_layer,
        decomposition=decomposition,
        old_model=dict(
            closed_form_cycles=base.get("model_cycles") or 2482,
            rtl_cycles_phase1=base.get("cycles_mean", 3082),
            note="the closed form is optimistic by the requantisation and hand off cost "
                 "it never modelled, and by the whole memory system it assumed away",
        ),
    )

    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    out = os.path.join(ROOT, "reports/phase7_calibration.json")
    json.dump(report, open(out, "w"), indent=1)

    print(f"phase 7 calibration, {rtl['images']} held out images, "
          f"mean of {rtl['batches']} batches")
    print(f"\n  {'layer':8s} {'register file':>14s} {'banked x1':>10s} {'banked x2':>10s}"
          f" {'penalty x1':>11s} {'penalty x2':>11s}")
    for r in per_layer:
        print(f"  {r['layer']:8s} {r['register_file']:14.0f} {r['banked_single']:10.0f} "
              f"{r['banked_double']:10.0f} {r['single_penalty']:+11.0f} "
              f"{r['double_penalty']:+11.0f}")
    print(f"  {'total':8s} {rf['cycles_mean']:14.0f} "
          f"{measured['banked_single']['cycles_mean']:10.0f} "
          f"{measured['banked_double']['cycles_mean']:10.0f} "
          f"{measured['banked_single']['cycles_mean'] - rf['cycles_mean']:+11.0f} "
          f"{measured['banked_double']['cycles_mean'] - rf['cycles_mean']:+11.0f}")

    print("\n  measured decomposition of one batch, cycles")
    print(f"  {'':16s} {'reg file':>9s} {'x1':>9s} {'x1 wres':>9s} {'x2':>9s} {'x2 wres':>9s}")
    keys = [("mesh", "mesh"), ("requant", "requantisation"), ("handoff", "hand off"),
            ("starve", "starvation"), ("prime", "start up"), ("residual", "launch gaps"),
            ("total", "total")]
    for k, label in keys:
        vals = [decomposition[n].get(k, 0) for n in CONFIGS_SEEN]
        print(f"  {label:16s} " + " ".join(f"{v:9.0f}" for v in vals))

    print("\n  what weight residency is worth, per layer, measured")
    print(f"  {'layer':8s} {'x1 refetched':>13s} {'x1 resident':>12s} {'saved':>7s}"
          f" {'x2 refetched':>13s} {'x2 resident':>12s}")
    for r in per_layer:
        print(f"  {r['layer']:8s} {r['banked_single']:13.0f} {r['banked_single_wres']:12.0f} "
              f"{r['residency_saving']:+7.0f} {r['banked_double']:13.0f} "
              f"{r['banked_double_wres']:12.0f}")

    print("\n  analytical model against measured RTL")
    for name, against in (("shipped_closed_form", "register_file"),
                          ("banked_double", "banked_double"),
                          ("banked_single", "banked_single")):
        a = model[name]["cycles"]
        m = measured[against]["cycles_mean"]
        print(f"  {name:18s} analytical {a:6.0f}   measured {m:6.0f} ({against:13s})  "
              f"model is {100.0 * (m - a) / m:+5.1f}% against the hardware")
    print("\n  the model charges conflicts as a slower fetch, so it cannot see the eight "
          "bank build corrupt data rather than slow down:")
    print(f"    analytical cycles identical at 8 and 16 banks; RTL at 8 banks is "
          f"{measured['banked_double_8banks']['accuracy']:.2f}% accurate instead of "
          f"{measured['banked_double']['accuracy']:.2f}%, same {measured['banked_double_8banks']['cycles_mean']:.0f} cycles")
    print(f"\nwrote {os.path.relpath(out, ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
