#!/usr/bin/env python3
"""Phase 7: run the whole network in RTL under several memory architectures and
write one JSON report with the measured cycles, stalls, conflicts and bit
exactness of each.

    python3 hardware/phase7_rtl.py --images 400

Configurations
  register file     the original multi port activation store, no transfer at all
  banked, 1 buffer  one banked buffer per operand: the fill and the compute cannot
                    overlap, so every tile waits for a full transfer
  banked, 2 buffers ping pong: the next tile is prefetched behind the current one
  banked, 8 banks   a double buffered build with half the banks that conv2 needs,
                    kept to show that the conflict counter catches the corruption
                    instead of the design failing silently
"""
import argparse
import json
import os
import shutil
import tempfile
import time
from typing import Dict, List, Optional

import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import chip.model.net_int_ref as R  # noqa: E402
import hardware.rtl_network as H  # noqa: E402

CONFIGS = [
    ("register_file", {"BANKED": 0, "DBUF": 1, "BANKS": 16, "WRES": 0}),
    ("banked_single", {"BANKED": 1, "DBUF": 0, "BANKS": 16, "WRES": 0}),
    ("banked_single_wres", {"BANKED": 1, "DBUF": 0, "BANKS": 16, "WRES": 1}),
    ("banked_double", {"BANKED": 1, "DBUF": 1, "BANKS": 16, "WRES": 0}),
    ("banked_double_wres", {"BANKED": 1, "DBUF": 1, "BANKS": 16, "WRES": 1}),
    ("banked_double_8banks", {"BANKED": 1, "DBUF": 1, "BANKS": 8, "WRES": 0}),
    # phase 8: the same machine with the buffers built from macro instances. The
    # numbers should be identical to banked_double_wres, and identical is the claim.
    ("banked_double_wres_sram", {"BANKED": 1, "DBUF": 1, "BANKS": 16, "WRES": 1,
                                 "SRAM": 1}),
]

COUNTERS = ["cycles", "tiles", "zero_ops", "requant_cycles", "mem_starve",
            "mem_fill", "mem_overlap", "mem_conflicts", "mem_oob", "mem_prime",
            "mem_defer", "buf_occupancy",
            "layer0_cycles", "layer1_cycles", "layer2_cycles"]


def run_config(name: str, params: Dict[str, int], batches: List, q, c, p,
               y, out) -> Dict[str, object]:
    t0 = time.time()
    cycles = []
    stalls = {k: [] for k in COUNTERS if k != "cycles"}
    bad = {"conv1": 0, "conv2": 0, "logits": 0}
    correct = 0
    n_img = 0
    worst = 0
    for bi, idx in enumerate(batches):
        x = X_[idx]
        ref = R.int_forward(x, q, c, p)
        d = tempfile.mkdtemp(prefix="t7_")
        try:
            H.build_inputs(R, x, q, p, d)
            res = H.run_rtl(d, params=params)
            if not res["ok"]:
                return dict(name=name, params=params, ok=False, reason=res["reason"],
                            log=res.get("log", "")[-800:])
            cmp = H.compare(res["a_dump"], res["lo_dump"], ref, n=8)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        st = res["stats"]
        cycles.append(st["cycles"])
        for k in stalls:
            stalls[k].append(st.get(k, 0))
        bad["conv1"] += cmp["conv1_bad"]
        bad["conv2"] += cmp["conv2_bad"]
        bad["logits"] += cmp["logits_bad"]
        worst = max(worst, cmp["conv1_max_delta"], cmp["conv2_max_delta"],
                    cmp["logits_max_delta"])
        correct += int(np.sum(np.array(cmp["rtl_argmax"]) == y[idx]))
        n_img += len(idx)
        if (bi + 1) % 10 == 0:
            print(f"    {name}: {bi + 1}/{len(batches)} batches, "
                  f"{np.mean(cycles):.0f} cycles mean", flush=True)
    rec = dict(name=name, params=params, ok=True,
               images=int(n_img), batches=len(batches),
               cycles_mean=float(np.mean(cycles)),
               cycles_total=int(np.sum(cycles)),
               max_layer_delta=int(worst),
               bit_exact=bool(worst == 0),
               accuracy=100.0 * correct / n_img,
               incorrect=int(n_img - correct),
               wall_s=round(time.time() - t0, 1))
    for k in stalls:
        rec[k + "_mean"] = float(np.mean(stalls[k]))
    out.append(rec)
    print(f"  {name:22s} cycles {rec['cycles_mean']:7.1f}  exact {rec['bit_exact']}  "
          f"acc {rec['accuracy']:.2f}  starve {rec['mem_starve_mean']:.0f}  "
          f"defer {rec['mem_defer_mean']:.0f}  conflicts {rec['mem_conflicts_mean']:.0f}",
          flush=True)
    return rec


def main(argv=None) -> int:
    global X_
    ap = argparse.ArgumentParser(description="phase 7 memory architectures in RTL")
    ap.add_argument("--images", type=int, default=400)
    ap.add_argument("--out", default="reports/phase7_rtl.json")
    ap.add_argument("--configs", default="", help="comma separated subset of names")
    args = ap.parse_args(argv)

    c, q = R.load_model()
    p = R.fixed_params(c)
    X, y, tr, te = R.split()
    X_ = X
    n_img = min(args.images, len(te))
    n_img -= n_img % 8
    batches = [te[i:i + 8] for i in range(0, n_img, 8)]

    want = [s for s in args.configs.split(",") if s]
    cfgs = [c for c in CONFIGS if not want or c[0] in want]

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    print(f"phase 7: {n_img} held out images, {len(batches)} batches, "
          f"{len(cfgs)} memory architectures")
    out: List[Dict[str, object]] = []
    for name, params in cfgs:
        run_config(name, params, batches, q, c, p, y, out)
    with open(args.out, "w") as f:
        json.dump(dict(images=int(n_img), batches=len(batches), configs=out), f, indent=2)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
