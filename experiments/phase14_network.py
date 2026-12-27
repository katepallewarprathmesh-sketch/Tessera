"""Phase 14, part B: the whole network on the banked activation store.

Part A (experiments/phase14_act_store.py) priced the store and proved it equivalent on a
recorded batch. This runs the network itself with the store swapped underneath it:

    400 held out images, 50 simulations of eight, every layer compared against the
    integer reference, on the shipped datapath with ACTSRAM = 1

The comparison that matters is against the same 400 images on the register file store,
which is reports/phase7_rtl.json's banked_double_wres_sram row: 3,406 cycles a batch and
98.75 percent. A banked store that costs cycles is allowed to, but the cost has to be
stated, and a banked store that changes an answer is a failure.

    python3 experiments/phase14_network.py                # ~5 min
    python3 experiments/phase14_network.py --images 40    # a quick look
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

ARCH = {"BANKED": 1, "DBUF": 1, "BANKS": 16, "SRAM": 1, "WRES": 1, "ACTSRAM": 1}
BASELINE = {"cycles_per_batch": 3406, "accuracy": 98.75, "bit_exact": True}


def _eda_path() -> str:
    path = os.environ.get("PATH", "")
    oss = os.path.expanduser("~/.cache/eda/oss-cad-suite/bin")
    return (oss + ":" + path) if os.path.isdir(oss) and oss not in path else path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="400 images on the banked activation store")
    ap.add_argument("--images", type=int, default=400)
    args = ap.parse_args(argv)

    os.environ["PATH"] = _eda_path()
    import chip.model.net_int_ref as R
    import hardware.rtl_network as RN

    c, q = R.load_model()
    params = R.fixed_params(c)
    X, y, _tr, te = R.split()

    n_img = min(args.images, len(te))
    n_img -= n_img % 8
    batches = [te[i:i + 8] for i in range(0, n_img, 8)]

    print(f"  {n_img} held out images, {len(batches)} simulations, activation store on macro banks")
    exact = dict(conv1=0, conv2=0, logits=0)
    cycles, correct, conflicted, dropped, failures = [], 0, 0, 0, []
    for bi, idx in enumerate(batches):
        r = RN.run_batch(R, c, q, params, X, y, idx, arch=ARCH)
        if not r.get("ok"):
            failures.append((bi, r.get("reason")))
            if r.get("tier_missing"):
                print("  " + r["reason"])
                return 1
            continue
        exact["conv1"] += int(r["conv1_exact"])
        exact["conv2"] += int(r["conv2_exact"])
        exact["logits"] += int(r["logits_exact"])
        correct += r["correct"]
        st = r["stats"]
        cycles.append(st["cycles"])
        conflicted += st["act_conflicts"]
        dropped += st["act_drops"]
        if (bi + 1) % 10 == 0:
            print(f"    {bi + 1}/{len(batches)} batches, {cycles[-1]} cycles, "
                  f"{correct}/{r['n'] * (bi + 1)} correct")

    if failures:
        print(f"  {len(failures)} batches failed: {failures[:3]}")
        return 1

    accuracy = round(100.0 * correct / n_img, 2)
    bit_exact = exact["conv1"] == len(batches) and exact["conv2"] == len(batches) \
        and exact["logits"] == len(batches)
    report = {
        "phase": 14,
        "what": "the whole network with the activation store on sixteen macro banks",
        "config": ARCH,
        "images": n_img,
        "batches": len(batches),
        "cycles_mean": float(sum(cycles) / len(cycles)),
        "cycles_total": int(sum(cycles)),
        "bit_exact": bit_exact,
        "layers_exact": {k: f"{v}/{len(batches)}" for k, v in exact.items()},
        "accuracy": accuracy,
        "incorrect": n_img - correct,
        "act_conflicts": int(conflicted),
        "act_drops": int(dropped),
        "baseline": BASELINE,
        "delta_cycles": float(sum(cycles) / len(cycles)) - BASELINE["cycles_per_batch"],
        "not_measured": [
            "macro area and access time: no memory compiler here",
            "the register file build's own 3,082 cycles is not buildable and is not the comparison",
        ],
    }
    out = os.path.join(ROOT, "reports", "phase14_network.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")

    print(f"  cycles a batch      {report['cycles_mean']:.0f}  "
          f"(register file store: {BASELINE['cycles_per_batch']}, "
          f"delta {report['delta_cycles']:+.0f})")
    print(f"  bit exact           {'yes' if bit_exact else 'NO'}  {report['layers_exact']}")
    print(f"  accuracy            {accuracy:.2f} %  ({n_img - correct} wrong of {n_img})")
    print(f"  store conflicts     {conflicted}   dropped writes {dropped}")
    print(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
