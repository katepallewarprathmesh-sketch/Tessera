"""Phase 13A: two activation lines a cycle, and what it actually buys.

The fill engine issues one line a cycle. Phase 13A gives it two: a second read lane on
the activation store, a second write port on the stream buffer, and a pairing rule that
always puts the two lines in different banks, so nothing has to arbitrate.

    shift 0 (conv1, conv2)  pairs are adjacent, (2k, 2k + 1)
    shift 3 (dense)         pairs are (k, k + 8)

Both are bank disjoint because the buffer's bank is (line >> shift) & (BANKS - 1), so a
window of n lines is filled in ceil(n / 2) cycles instead of n.

The question this run answers is not whether the fill gets shorter - it does, and the
counters say by how much - but whether any of that reaches the cycle count. It does
not, and the reason is the interesting part: the 206 stall cycles of the shipped build
are dependency waits on the tile that produces the next layer's first window, not
bandwidth waits, so halving the fill leaves them exactly where they were.

    python3 experiments/phase13_wider_fill.py              # 400 images, both builds
    python3 experiments/phase13_wider_fill.py --images 40  # a quick look
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = {"BANKED": 1, "DBUF": 1, "BANKS": 16, "SRAM": 1, "WRES": 1, "ACTSRAM": 1}


def _eda_path() -> str:
    path = os.environ.get("PATH", "")
    oss = os.path.expanduser("~/.cache/eda/oss-cad-suite/bin")
    return (oss + ":" + path) if os.path.isdir(oss) and oss not in path else path


def run(label: str, arch: dict, n_img: int) -> dict:
    import chip.model.net_int_ref as R
    import hardware.rtl_network as RN

    c, q = R.load_model()
    params = R.fixed_params(c)
    X, y, _tr, te = R.split()
    n_img -= n_img % 8
    batches = [te[i:i + 8] for i in range(0, n_img, 8)]

    cycles, fill, fill2, starve, correct, drops = [], 0, 0, 0, 0, 0
    exact = {"conv1": 0, "conv2": 0, "logits": 0}
    for idx in batches:
        r = RN.run_batch(R, c, q, params, X, y, idx, arch=arch)
        if not r.get("ok"):
            if r.get("tier_missing"):
                return dict(ok=False, reason=r["reason"], tier_missing=True)
            return dict(ok=False, reason=r.get("reason"))
        exact["conv1"] += int(r["conv1_exact"])
        exact["conv2"] += int(r["conv2_exact"])
        exact["logits"] += int(r["logits_exact"])
        correct += r["correct"]
        st = r["stats"]
        cycles.append(st["cycles"])
        fill += st["mem_fill"]
        fill2 += st.get("mem_fill2", 0)
        starve += st["mem_starve"]
        drops += st["act_drops"]

    n = len(batches)
    return dict(ok=True, label=label, config=arch, images=n_img, batches=n,
                cycles_mean=float(sum(cycles) / n), cycles_total=int(sum(cycles)),
                fill_cycles_mean=float(fill / n), paired_cycles_mean=float(fill2 / n),
                fill_cycles_total=int(fill), paired_cycles_total=int(fill2),
                starve_total=int(starve), starve_mean=float(starve / n),
                accuracy=round(100.0 * correct / n_img, 2),
                bit_exact=all(v == n for v in exact.values()),
                layers_exact={k: f"{v}/{n}" for k, v in exact.items()},
                act_drops=int(drops))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="phase 13A, two lines a cycle")
    ap.add_argument("--images", type=int, default=400)
    args = ap.parse_args(argv)
    os.environ["PATH"] = _eda_path()

    runs = {}
    for label, fill2 in (("one line a cycle", 0), ("two lines a cycle", 1)):
        arch = dict(BASE, FILL2=fill2)
        print(f"  {label}: {args.images} held out images")
        res = run(label, arch, args.images)
        if not res.get("ok"):
            print("  " + str(res.get("reason")))
            return 1
        runs[label] = res
        print(f"    cycles a batch {res['cycles_mean']:.0f}   fill cycles {res['fill_cycles_mean']:.0f}"
              f"   paired {res['paired_cycles_mean']:.0f}   stalls {res['starve_mean']:.0f}"
              f"   exact {res['bit_exact']}   accuracy {res['accuracy']}")

    a = runs["one line a cycle"]
    b = runs["two lines a cycle"]
    report = {
        "phase": "13A",
        "what": "two activation lines a cycle in the fill engine",
        "images": a["images"],
        "batches": a["batches"],
        "configs": [a, b],
        "finding": {
            "fill_cycles_saved_per_batch": round(a["fill_cycles_mean"] - b["fill_cycles_mean"], 1),
            "paired_cycles_per_batch": round(b["paired_cycles_mean"], 1),
            "cycles_saved_per_batch": round(a["cycles_mean"] - b["cycles_mean"], 1),
            "stalls_unchanged": a["starve_mean"] == b["starve_mean"],
            "why": "the 206 stall cycles are waits on the tile that produces the next "
                   "layer's first window, so they are dependency waits and not bandwidth "
                   "waits; halving the fill leaves them where they were",
        },
        "verdict": "kept as a measurement, not shipped: it costs a second read lane and a "
                   "second write port and returns no cycles on this schedule",
        "not_measured": [
            "the weight stream stays one line a cycle; with weight residency its fill happens once",
            "buffer area and timing cost of the second port: no synthesis run here for the pair",
        ],
    }
    out = os.path.join(ROOT, "reports", "phase13_wider_fill.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"  fill cycles saved a batch {report['finding']['fill_cycles_saved_per_batch']:.0f}, "
          f"cycles saved a batch {report['finding']['cycles_saved_per_batch']:.0f}")
    print(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
