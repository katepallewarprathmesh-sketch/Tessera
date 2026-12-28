"""The spike probe: is there enough event sparsity in the product's own workload?

Section 11.3 of the plan keeps the spiking direction behind a three day probe with a 1.5x kill
criterion, and the thing that decides it is not how clever an event datapath could be. It is how
many of the operands the product actually multiplies are zero, because an event datapath spends its
time on the non zeros and nothing else.

Two tiers, and they answer different questions.

**Tier A is the gate.** The shipped int8 network, on the same four hundred held out digits the
hardware page reports, run through the bit exact integer reference. For every array operand the
network feeds a MAC array, this counts how many of those values are zero, which is the fraction an
event datapath could skip, and prices the two datapaths in multiplies. It also prices the payload:
a dense tap carries eight bits and an event carries a coordinate as well, so events have to skip
more than a third of the work before they are worth carrying at all.

**Tier B is calibration, not the gate.** The Gibbs sweeps measured in `reports/extropic_probe.json`
are somebody else's real algorithm on graphs shaped like a sampling chip's, and they show what a good
event rate looks like (three to twenty four times fewer field updates than a dense sweep). That is
what an event datapath can buy on a workload built for it. It says nothing about ours, and an earlier
note in the plan proposed swapping the gate's workload for it. That was wrong, and this file says so:
a gate about our machine has to be measured on the work our machine does.

What the probe cannot settle, and does not pretend to: whether a spiking network at the same accuracy
keeps this much sparsity. That needs a trained LIF model and an integer reference for its dynamics,
which is a generation, not a probe. Tier A is the necessary condition. It is not the sufficient one.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports", "spike_probe.json")
MODEL = os.path.join(ROOT, "chip", "model")

# the payload a dense tap carries and the payload an event has to carry instead: eight bits of
# value either way, plus a coordinate for the event. Six bits addresses a 36 position tile.
DENSE_BITS = 8
EVENT_BITS = 14
GATE = 1.5


def load_reference():
    spec = importlib.util.spec_from_file_location("net_int_ref",
                                                  os.path.join(MODEL, "net_int_ref.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="is the product's workload sparse enough for events")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    ref = load_reference()
    c, q = ref.load_model()
    X, y, tr, te = ref.split()
    x, yy = X[te], y[te]
    out = ref.int_forward(x, q, c)
    predicted = out["logits"].argmax(1)
    accuracy = float((predicted == yy).mean() * 100.0)

    # the three operands the network feeds a MAC array, and each one's fan out
    layers = [
        ("convolution 1", x, 8),
        ("convolution 2", out["q1"], 8),
        ("classifier", out["q2"], 10),
    ]
    rows = []
    dense_total = event_total = 0
    mask_bits_total = 0
    n_img = int(x.shape[0])
    for name, operand, fanout in layers:
        flat = np.asarray(operand).reshape(operand.shape[0], -1)
        nonzero = int((flat != 0).sum())
        dense = int(flat.size * fanout)
        event = int(nonzero * fanout)
        dense_total += dense // n_img
        event_total += event // n_img
        # the floor for any encoding of "which positions are non zero": the entropy of the mask
        p_nz = nonzero / flat.size
        p_nz = min(max(p_nz, 1e-9), 1 - 1e-9)
        entropy = -(p_nz * np.log2(p_nz) + (1 - p_nz) * np.log2(1 - p_nz))
        mask_bits = entropy * flat.shape[1] / n_img
        mask_bits_total += mask_bits
        rows.append({"layer": name, "operands_per_image": int(flat.shape[1]),
                     "nonzero_fraction": float(p_nz),
                     "mask_entropy_bits_per_position": float(entropy),
                     "fanout": int(fanout), "dense_macs_per_image": dense // n_img,
                     "event_macs_per_image": event // n_img})
    ratio = dense_total / max(event_total, 1)

    # bits, not just multiplies. An operand is delivered to the array once per tap and reused
    # across its fan out, so the dense stream is one eight bit value per position, and an event
    # stream is a coordinate plus a value. Comparing per multiply instead would count the
    # broadcast copies of a value as if they had to be moved, which is not how the array reads.
    positions = sum(r["operands_per_image"] for r in rows)
    values = sum(r["event_macs_per_image"] / r["fanout"] for r in rows)
    dense_bits = positions * DENSE_BITS
    event_bits = values * EVENT_BITS
    floor_bits = mask_bits_total + values * DENSE_BITS
    bits_ratio = dense_bits / max(event_bits, 1)
    floor_ratio = dense_bits / max(floor_bits, 1)
    break_even_sparsity = 1.0 - DENSE_BITS / EVENT_BITS
    zeros_for_gate = 1.0 - (DENSE_BITS / EVENT_BITS) / GATE

    tier_b = {}
    probe_path = os.path.join(ROOT, "reports", "extropic_probe.json")
    if os.path.isfile(probe_path):
        probe = json.load(open(probe_path))
        tier_b = {"graphs": {k: {"flip_fraction": v.get("flip_fraction"),
                                 "dense_to_event_ratio": v.get("dense_to_event_ratio")}
                             for k, v in probe.get("graphs", {}).items()},
                  "note": "somebody else's real algorithm, where an event datapath touches three "
                          "to twenty four times fewer fields than a dense sweep; calibration for "
                          "what a good event rate looks like, not the gate for our workload"}

    verdict = {
        "gate": GATE,
        "dense_to_event_macs": ratio,
        "dense_to_event_bits_coordinate_per_event": bits_ratio,
        "dense_to_event_bits_mask_floor": float(floor_ratio),
        "passes_on_multiples": bool(ratio >= GATE),
        "passes_on_bits": bool(bits_ratio >= GATE),
        "clears_at_the_floor": bool(floor_ratio >= GATE),
        "break_even_sparsity": break_even_sparsity,
        "zeros_needed_to_clear_the_gate": float(zeros_for_gate),
        "what_it_means": "",
    }
    if verdict["passes_on_bits"]:
        verdict["what_it_means"] = (
            "the shipped network leaves enough of its operands at zero that an event datapath "
            "would carry fewer bits as well as perform fewer multiplies, so the direction has "
            "headroom on the product's own workload and the remaining question is accuracy")
    elif verdict["clears_at_the_floor"]:
        verdict["what_it_means"] = (
            "the multiplies fall by %.2f and the bits only clear the gate at the information "
            "theoretic floor (%.2f), which no real encoder reaches: with a coordinate per event "
            "the bits are a wash (%.2f). The gate is not cleared on implementable evidence, so "
            "the direction stays retired until a sparse contract can fund a run length decoder"
            % (ratio, floor_ratio, bits_ratio))
    else:
        verdict["what_it_means"] = (
            "the operands are not sparse enough for an event datapath to save a multiple of the "
            "work at all, so the direction is retired on this workload with the number recorded")

    print(f"spike probe  ·  the shipped int8 network on {len(te)} held out digits "
          f"({accuracy:.2f} % correct, bit exact)")
    print(f"  {'layer':14s} {'operands':>9s} {'non zero':>9s} {'dense MACs':>11s} "
          f"{'event MACs':>11s}")
    for r in rows:
        print(f"  {r['layer']:14s} {r['operands_per_image']:9d} "
              f"{r['nonzero_fraction'] * 100:8.1f}% {r['dense_macs_per_image']:11d} "
              f"{r['event_macs_per_image']:11d}")
    print(f"  the whole network: {dense_total} dense MACs against {event_total} event MACs a "
          f"image, ratio {ratio:.2f}")
    print(f"  in bits: {bits_ratio:.2f} with a coordinate per event ({EVENT_BITS} against "
          f"{DENSE_BITS}), {floor_ratio:.2f} at the mask entropy floor; the gate needs "
          f"{zeros_for_gate * 100:.0f} % zeros to clear on a coordinate encoding")
    print(f"  tier B, somebody else's sampling algorithms: "
          f"{', '.join(f'{k} {v['dense_to_event_ratio']:.1f}' for k, v in tier_b.get('graphs', {}).items() if v.get('dense_to_event_ratio'))}")
    print(f"  verdict: {verdict['what_it_means']}")

    payload = {"reference": {"held_out": int(len(te)), "accuracy": accuracy,
                             "note": "the bit exact integer path the RTL is compared against"},
               "payload_bits": {"dense": DENSE_BITS, "event": EVENT_BITS,
                                "coordinate_bits": EVENT_BITS - DENSE_BITS},
               "layers": rows,
               "totals": {"dense_macs_per_image": dense_total,
                          "event_macs_per_image": event_total,
                          "nonzero_fraction": event_total / max(dense_total, 1),
                          "mask_entropy_bits_per_image": mask_bits_total,
                          "dense_bits_per_image": dense_bits,
                          "event_bits_per_image_coordinate": event_bits,
                          "event_bits_per_image_floor": floor_bits},
               "tier_b_calibration": tier_b,
               "verdict": verdict,
               "limits": ["this is the shipped network's activations, not a spiking network's "
                          "spikes at equal accuracy, which is the harder half of the question",
                          "the current mesh has no zero skip and no per element gating, so every "
                          "one of these zeros still costs a cycle until an event contract exists",
                          "the coordinate width is an estimate for a 36 position tile and is the "
                          "reason the bits column, not the multiplies column, decides the gate"]}
    with open(a.out, "w") as fh:
        json.dump(payload, fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
