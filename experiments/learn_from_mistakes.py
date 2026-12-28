"""Does the learner improve from its mistakes, or only from more measurements?

The two are easy to confuse and they are not the same claim:

- **from data**: the corpus grows, the model is refitted on it, and the errors fall because there
  is more evidence. Any fitter does this and it says nothing about self improvement.
- **from mistakes**: the residuals the model left behind are read back into its next prediction,
  so a region it has been over-predicting is corrected and a spread it has been under-stating is
  widened. That is what makes the loop self improving rather than merely cumulative.

The test is a walk forward. The catalogue is put in the order its designs were measured in, the
oldest twenty four are the corpus at the start, and the rest arrive in blocks of six, exactly as
a search would spend them. At every block the model is fitted on everything measured so far and
asked about the block it has not seen. Three policies answer the same question:

    static           fitted once on the first block and never updated
    data             refitted on every measurement so far
    data+hard        refitted, with the rows it was wrong about sampled more often
    data+mistakes    refitted, then its residuals are corrected, calibrated and refused

The control that keeps this honest: the same walk with the order shuffled. If the improvement
appears in both, it comes from having more measurements and from the corpus getting easier, not
from the trajectory. A ledger that only helps in measurement order is a ledger that has learned
the eras rather than the errors, and the report would say so.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from genesis import lab
from genesis.learner import SelfLearner, cycles_per_tap, encode
from genesis.mistakes import Ledger, region
from genesis.schema import ArchSpec

ROOT = lab.ROOT
RECORDS = lab.RECORDS
OUT = os.path.join(ROOT, "reports", "self_learner_mistakes.json")

FIRST, BLOCK, SIZE = 24, 6, 8
CONFIG = dict(members=5, guard=True, max_epochs=400, patience=25)


def load():
    """Every measured eight by eight design, in the order the generations measured it in."""
    out = []
    for name in sorted(os.listdir(RECORDS)):
        if not name.endswith(".json"):
            continue
        rec = json.load(open(os.path.join(RECORDS, name)))
        sy = rec.get("synth") or {}
        if not isinstance(sy.get("cells"), (int, float)) or sy["cells"] <= 0:
            continue
        spec = ArchSpec.from_dict(dict(name=rec["candidate"], generation=rec["generation"],
                                       parents=tuple(rec.get("parents", [])),
                                       mutation=rec["mutation"], fabric=rec["arch"]))
        if spec.fabric.rows != SIZE or spec.fabric.cols != SIZE:
            continue
        out.append((era(spec.name), spec.name, spec, float(sy["cells"]),
                    cycles_per_tap(spec)))
    out.sort(key=lambda r: (r[0], r[1], r[2].digest()))
    return [(s, c) for _e, _n, s, c, _t in out]


def era(name: str) -> int:
    """The generation a design belongs to, recovered from its name.

    A record carries no timestamp, so the walk needs an order that survives a fresh checkout.
    The generation in the name is the era the design was measured in, and the loop's own probes
    are named apart from the generations, which puts them last because they are the newest.
    """
    m = re.match(r"g(\d+)_", name)
    if m:
        return int(m.group(1))
    return 90 if name.startswith("sl_") else 0


def relative(pred_log: np.ndarray, cells: np.ndarray) -> np.ndarray:
    return np.abs(10.0 ** pred_log - cells) / cells


def walk(pool, order_seed=None):
    """One walk forward, three policies, fits shared between the two that need them."""
    idx = list(range(len(pool)))
    if order_seed is not None:
        idx = list(np.random.default_rng(order_seed).permutation(len(pool)))
    first, rest = idx[:FIRST], idx[FIRST:]
    blocks = [rest[i:i + BLOCK] for i in range(0, len(rest), BLOCK)]
    static = SelfLearner(seed=0, **CONFIG)
    for i in first:
        static.observe(pool[i][0], np.log10(pool[i][1]))
    static.fit()
    rows = []
    # the ledger is fed out of sample and only out of sample: a residual the model made on a
    # design it had already fitted is not a mistake, it is a memory, and a threshold taken from
    # memories fires on everything
    ledger = Ledger()
    residuals: Dict[str, float] = {}
    for b, block in enumerate(blocks):
        seen = first + [i for blk in blocks[:b] for i in blk]
        specs = [pool[i][0] for i in block]
        cells = np.array([pool[i][1] for i in block])
        m = SelfLearner(seed=b, **CONFIG)
        for i in seen:
            m.observe(pool[i][0], np.log10(pool[i][1]))
        m.fit()
        raw, raw_sd = m.predict(specs)
        # hard example mining: the rows the model was wrong about are sampled more often, so the
        # residual becomes training material instead of only a post hoc correction
        hard = SelfLearner(seed=b, **CONFIG)
        for i in seen:
            hard.observe(pool[i][0], np.log10(pool[i][1]))
        if residuals:
            r = np.array([abs(residuals.get(pool[i][0].digest(), 0.0)) for i in seen])
            scale = float(np.median(r[r > 0])) if (r > 0).any() else 1.0
            w = 1.0 + np.clip(r / max(scale, 1e-9), 0.0, 3.0)
        else:
            w = None
        hard.fit(weights=w)
        h_raw, h_sd = hard.predict(specs)
        s_raw, s_sd = static.predict(specs)
        before = ledger.summary()
        corr, corr_sd, refuse = ledger.correct(specs, raw, raw_sd)
        answered = ~refuse
        rank = np.argsort(corr_sd)
        keep = int(round(0.7 * len(rank))) or 1
        chosen = np.zeros(len(rank), dtype=bool)
        chosen[rank[:keep]] = True
        rows.append({
            "block": b + 1, "n": len(block), "corpus": len(seen),
            "names": [pool[i][0].name for i in block],
            "static": {"median_error": float(np.median(relative(s_raw, cells))),
                       "blunders": int((relative(s_raw, cells) > 0.25).sum())},
            "data": {"median_error": float(np.median(relative(raw, cells))),
                     "blunders": int((relative(raw, cells) > 0.25).sum())},
            "abs_err": {"static": [float(v) for v in np.abs(np.log10(10 ** s_raw)
                                                            - np.log10(cells))],
                        "data": [float(v) for v in np.abs(raw - np.log10(cells))],
                        "hard": [float(v) for v in np.abs(h_raw - np.log10(cells))],
                        "mistakes": [float(v) for v in np.abs(corr - np.log10(cells))]},
            "hard": {"median_error": float(np.median(relative(h_raw, cells))),
                     "blunders": int((relative(h_raw, cells) > 0.25).sum())},
            "mistakes": {"median_error": float(np.median(relative(corr, cells))),
                         "blunders": int((relative(corr, cells) > 0.25).sum()),
                         "refused": int(refuse.sum()),
                         "median_error_answered": (
                             float(np.median(relative(corr[answered], cells[answered])))
                             if answered.any() else None),
                         "coverage": float(answered.mean()),
                         "median_error_seventy": float(
                             np.median(relative(corr[chosen], cells[chosen]))),
                         "median_error_raw_seventy": float(
                             np.median(relative(raw[chosen], cells[chosen])))},
            "ledger": {"n": int(before["n"]),
                       "scale": float(before["scale"]) if before["n"] else 1.0,
                       "threshold": (float(before["threshold"])
                                     if before.get("threshold") is not None else None),
                       "global_bias": float(before["global_bias"]) if before["n"] else 0.0},
        })
        # the block is measured now, so its predictions become the ledger's mistakes
        for i, spec in enumerate(specs):
            ledger.note(spec, float(raw[i]), np.log10(cells[i]), float(raw_sd[i]))
            residuals[spec.digest()] = float(np.log10(cells[i]) - raw[i])
    return rows


def halves(rows, policy, key="median_error"):
    vals = [r[policy][key] for r in rows if r[policy][key] is not None]
    if not vals:
        return {"first": None, "second": None, "change": None}
    cut = max(1, len(vals) // 2)
    a, b = float(np.median(vals[:cut])), float(np.median(vals[cut:]))
    return {"first": a, "second": b, "change": (b - a) / a if a else None}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="walk the catalogue forward and read the residuals")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--orders", type=int, default=8,
                    help="how many shuffled orders the control walks")
    a = ap.parse_args(argv)

    pool = load()
    if len(pool) < FIRST + BLOCK * 2:
        print("  the catalogue is too small to walk forward")
        return 1
    print(f"mistakes  ·  {len(pool)} measured designs in measurement order  ·  first {FIRST}, "
          f"then blocks of {BLOCK}")
    t0 = time.time()
    ordered = walk(pool)
    shuffled = walk(pool, order_seed=0)
    orders = [walk(pool, order_seed=s) for s in range(a.orders)]
    print(f"  one walk in measurement order, {a.orders} shuffled  ({time.time() - t0:.0f} s)")

    def table(rows, label):
        print(f"\n  {label}")
        print("    block  n  corpus   static    data    hard  mistakes  refused   coverage")
        for r in rows:
            print(f"    {r['block']:5d} {r['n']:2d} {r['corpus']:6d}   "
                  f"{r['static']['median_error'] * 100:6.1f}% {r['data']['median_error'] * 100:6.1f}% "
                  f"{r['hard']['median_error'] * 100:6.1f}% "
                  f"{r['mistakes']['median_error'] * 100:8.1f}%  {r['mistakes']['refused']:5d} "
                  f"{r['mistakes']['coverage'] * 100:8.1f}%")

    table(ordered, "in measurement order")
    table(shuffled, "the same walk, shuffled (the control)")

    def paired_multi(walks, reference="data"):
        """The same paired comparison pooled over every shuffled order: more designs, and a
        difference that survives eight orderings is a difference worth publishing."""
        rng = np.random.default_rng(1)
        ref = np.array([v for rows in walks for r in rows for v in r["abs_err"][reference]])
        out = {}
        for policy in ("static", "hard", "mistakes"):
            d = np.array([v for rows in walks for r in rows
                          for v in np.array(r["abs_err"][policy])
                          - np.array(r["abs_err"][reference])])
            boot = np.array([d[rng.integers(0, len(d), len(d))].mean() for _ in range(4000)])
            lo, hi = np.percentile(boot, [2.5, 97.5])
            out[policy] = {"mean_difference_decades": float(d.mean()),
                           "ci_low": float(lo), "ci_high": float(hi),
                           "designs_better": int((d < -1e-9).sum()),
                           "designs_worse": int((d > 1e-9).sum()),
                           "separated": bool(lo > 0 or hi < 0)}
        out["reference"] = reference
        out["n"] = int(len(ref))
        out["orders"] = len(walks)
        return out

    def paired(rows, reference="data"):
        """Per design, how much worse each policy is than the reference, with an interval.

        Blocks of six are too small to compare by median alone, so the comparison is paired on
        the forty designs the walk predicted and bootstrapped over them.
        """
        rng = np.random.default_rng(0)
        ref = np.array([v for r in rows for v in r["abs_err"][reference]])
        out = {}
        for policy in ("static", "hard", "mistakes"):
            d = np.array([v for r in rows for v in r["abs_err"][policy]]) - ref
            boot = np.array([d[rng.integers(0, len(d), len(d))].mean() for _ in range(4000)])
            lo, hi = np.percentile(boot, [2.5, 97.5])
            out[policy] = {"mean_difference_decades": float(d.mean()),
                           "ci_low": float(lo), "ci_high": float(hi),
                           "designs_better": int((d < -1e-9).sum()),
                           "designs_worse": int((d > 1e-9).sum()),
                           "separated": bool(lo > 0 or hi < 0)}
        out["reference"] = reference
        out["n"] = int(len(ref))
        return out

    summary = {}
    paired_out = {"ordered": paired(ordered), "shuffled": paired(shuffled),
                  "shuffled_orders": paired_multi(orders)}
    for label, rows in (("ordered", ordered), ("shuffled", shuffled)):
        summary[label] = {
            "seventy_percent": {
                "with_ledger": float(np.median([r["mistakes"]["median_error_seventy"]
                                                for r in rows])),
                "without": float(np.median([r["mistakes"]["median_error_raw_seventy"]
                                            for r in rows]))},
            "static": halves(rows, "static"),
            "data": halves(rows, "data"),
            "hard": halves(rows, "hard"),
            "mistakes": halves(rows, "mistakes"),
            "mistakes_answered": halves(rows, "mistakes", "median_error_answered"),
            "blunders": {"static": sum(r["static"]["blunders"] for r in rows),
                         "data": sum(r["data"]["blunders"] for r in rows),
                         "hard": sum(r["hard"]["blunders"] for r in rows),
                         "mistakes": sum(r["mistakes"]["blunders"] for r in rows)},
            "refused": sum(r["mistakes"]["refused"] for r in rows),
            "predicted": sum(r["n"] for r in rows),
        }
    print("\n  first half of the walk against the second, median error over a block:")
    for label in ("ordered", "shuffled"):
        s = summary[label]
        line = f"    {label:9s}"
        for policy in ("static", "data", "hard", "mistakes"):
            h = s[policy]
            line += (f"   {policy} {h['first'] * 100:5.1f}% to {h['second'] * 100:5.1f}%"
                     f" ({h['change'] * 100:+.0f}%)")
        print(line)
        b = s["blunders"]
        print(f"    {'':9s}   designs off by more than a quarter: static {b['static']}, "
              f"data {b['data']}, mining {b['hard']}, with the ledger {b['mistakes']} "
              f"of {s['predicted']} predicted")
        sv = s["seventy_percent"]
        print(f"    {'':9s}   answering the safer seven in ten: median error "
              f"{sv['without'] * 100:.1f}% before the ledger, {sv['with_ledger'] * 100:.1f}% after")
    print("\n  paired against plain refitting, per design, in decades of cells:")
    pm = paired_out["shuffled_orders"]
    for policy in ("static", "hard", "mistakes"):
        c = pm[policy]
        print(f"    {pm['orders']} orders {policy:9s} {c['mean_difference_decades']:+.4f} "
              f"[{c['ci_low']:+.4f}, {c['ci_high']:+.4f}]  "
              f"{c['designs_better']} better, {c['designs_worse']} worse of {pm['n']}"
              f"{'  separated' if c['separated'] else '  not separated'}")
    for label, pv in paired_out.items():
        if label == "shuffled_orders":
            continue
        for policy in ("static", "hard", "mistakes"):
            c = pv[policy]
            print(f"    {label:9s} {policy:9s} {c['mean_difference_decades']:+.4f} "
                  f"[{c['ci_low']:+.4f}, {c['ci_high']:+.4f}]  "
                  f"{c['designs_better']} designs better, {c['designs_worse']} worse"
                  f"{'  separated' if c['separated'] else '  not separated'}")
    out = {"protocol": {"first_block": FIRST, "block": BLOCK, "size": SIZE,
                        "config": CONFIG,
                        "order": "the generation in each name, then the name, then the digest; "
                                 "a record carries no timestamp",
                        "note": "every prediction is scored against a mapped cell count; the "
                                 "shuffled walk is the control for a corpus that gets easier"},
           "pool": len(pool), "ordered": ordered, "shuffled": shuffled,
           "summary": summary, "paired": paired_out}
    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
