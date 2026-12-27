"""Hardware in the loop, v1: a surrogate that proposes, RTL that decides.

The design space here is the datapath's own architecture switches, and the oracle is not a
model of the design: it is a simulation of it. Every candidate the loop proposes is built
and run on eight held out digits, and the number that comes back is what the loop learns
from. Nothing in the search is allowed to be cheaper than the thing it is predicting.

What the loop does:

  1. propose   a Gaussian process over the switches, with expected improvement as the
               acquisition and the posterior standard deviation as the uncertainty
  2. check     a legality filter whose every rule cites the measurement that produced it,
               so an infeasible point is rejected from evidence and not from taste
  3. measure   run the candidate in Icarus, keep cycles, stalls, dropped writes and
               whether every layer matched the integer reference
  4. refit     after each result, and report the surrogate's own error on the points it
               was not fitted on, because a surrogate nobody audits is a guess

Baselines: the same RTL budget spent on random proposals, over three seeds. The honest
question is whether the surrogate buys anything, and the answer is reported whichever
way it comes out.

    python3 experiments/hil_loop.py                  # ~4 min
    python3 experiments/hil_loop.py --budget 6 --seeds 2
"""

from __future__ import annotations

import argparse
import json
import os
import time
from typing import Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys
sys.path.insert(0, ROOT)

# the switches, and the values each may take. This is the datapath's own knob panel:
# nothing here is a rewrite, everything is a parameter npu_top already carries.
SPACE: Dict[str, List[int]] = {
    "BANKED":   [0, 1],
    "DBUF":     [0, 1],
    "BANKS":    [16, 32],
    "WRES":     [0, 1],
    "SRAM":     [0, 1],
    "ACTSRAM":  [0, 1],
    "FILL2":    [0, 1],
    "PIPE":     [0, 1],
}

# every rule cites the measurement that makes it a rule
LEGALITY: List[Tuple[str, str]] = [
    ("BANKED", "the flat path is the reference, not a candidate: 3,082 cycles and "
               "2.049 mm2 of register file, which is not memory that can be built "
               "(phase 7 and phase 11)"),
    ("SRAM", "a macro buffer only exists on the banked path; the flat path reads the "
             "register file directly (phase 7: 3,082 cycles, not buildable)"),
    ("ACTSRAM", "the banked store serves one line a cycle to the DMA, and the flat path "
                "has no DMA line read at all (phase 14 trace: 1,139 line reads a batch)"),
    ("FILL2", "a second line a cycle needs the second read lane on the banked store "
              "(phase 13A: 1,139 -> 885 fill cycles)"),
]


def legal(cfg: Dict[str, int]) -> Optional[str]:
    """Is this candidate physically meaningful? Returns the reason when it is not."""
    if not cfg["BANKED"]:
        return "BANKED=0: the register file store is the reference, not a buildable candidate"
    if cfg["SRAM"] and not cfg["BANKED"]:
        return "SRAM without BANKED: a macro buffer only exists on the banked path"
    if cfg["ACTSRAM"] and not cfg["BANKED"]:
        return "ACTSRAM without BANKED: the flat path has no DMA line read to serve"
    if cfg["FILL2"] and not (cfg["BANKED"] and cfg["ACTSRAM"]):
        return "FILL2 without the banked macro store: there is no second read lane"
    return None


def encode(cfg: Dict[str, int]) -> List[float]:
    return [float(cfg[k]) for k in SPACE]


def samples(rng) -> Dict[str, int]:
    return {k: int(rng.choice(v)) for k, v in SPACE.items()}


# --------------------------------------------------------------------------- oracle
class Oracle:
    """The RTL, with a cache. A repeated proposal costs nothing and is noted as such."""

    def __init__(self, screen_images: int = 8):
        import chip.model.net_int_ref as R
        import hardware.rtl_network as RN
        self.R, self.RN = R, RN
        self.c, self.q = R.load_model()
        self.params = R.fixed_params(self.c)
        self.X, self.y, _tr, self.te = R.split()
        self.idx = self.te[:screen_images]
        self.cache: Dict[str, dict] = {}
        self.runs = 0

    def __call__(self, cfg: Dict[str, int]) -> dict:
        key = json.dumps(cfg, sort_keys=True)
        if key in self.cache:
            out = dict(self.cache[key])
            out["cached"] = True
            return out
        res = self.RN.run_batch(self.R, self.c, self.q, self.params, self.X, self.y,
                                self.idx, arch=cfg)
        self.runs += 1
        if not res.get("ok"):
            out = dict(ok=False, reason=res.get("reason"), tier_missing=res.get("tier_missing"))
        else:
            st = res["stats"]
            out = dict(ok=True, cycles=float(st["cycles"]), stalls=float(st["mem_starve"]),
                       fill=float(st["mem_fill"]), fill2=float(st.get("mem_fill2", 0)),
                       drops=float(st["act_drops"]),
                       exact=bool(res["conv1_exact"] and res["conv2_exact"] and res["logits_exact"]),
                       correct=int(res["correct"]))
        self.cache[key] = out
        return dict(out)


# ------------------------------------------------------------------------ surrogate
class Surrogate:
    """Gaussian process over the switches, expected improvement as the acquisition."""

    def __init__(self, seed: int = 0):
        self.X: List[List[float]] = []
        self.y: List[float] = []
        self.seed = seed

    def fit(self):
        import numpy as np
        from sklearn.gaussian_process import GaussianProcessRegressor
        from sklearn.gaussian_process.kernels import Matern, WhiteKernel, ConstantKernel
        kernel = ConstantKernel(1.0, (1e-2, 1e3)) * Matern(length_scale=1.0, nu=2.5) \
            + WhiteKernel(noise_level=1e-6, noise_level_bounds=(1e-9, 1e-1))
        gp = GaussianProcessRegressor(kernel=kernel, normalize_y=True,
                                      n_restarts_optimizer=2, random_state=self.seed)
        gp.fit(np.array(self.X), np.array(self.y))
        return gp

    def propose(self, candidates: List[Dict[str, int]], best: float) -> Dict[str, int]:
        import numpy as np
        from scipy.stats import norm
        gp = self.fit()
        Xc = np.array([encode(c) for c in candidates])
        mu, sd = gp.predict(Xc, return_std=True)
        sd = np.maximum(sd, 1e-9)
        imp = best - mu
        z = imp / sd
        ei = imp * norm.cdf(z) + sd * norm.pdf(z)
        return candidates[int(np.argmax(ei))]

    def leave_one_out(self) -> float:
        """Mean absolute error of the surrogate on points it was not fitted on."""
        import numpy as np
        from sklearn.gaussian_process import GaussianProcessRegressor
        from sklearn.gaussian_process.kernels import Matern, WhiteKernel, ConstantKernel
        X = np.array(self.X)
        y = np.array(self.y)
        if len(y) < 4:
            return float("nan")
        errs = []
        for i in range(len(y)):
            m = np.ones(len(y), dtype=bool)
            m[i] = False
            gp = GaussianProcessRegressor(
                kernel=ConstantKernel(1.0, (1e-2, 1e3)) * Matern(length_scale=1.0, nu=2.5)
                + WhiteKernel(noise_level=1e-6, noise_level_bounds=(1e-9, 1e-1)),
                normalize_y=True, n_restarts_optimizer=0, random_state=self.seed)
            gp.fit(X[m], y[m])
            errs.append(abs(float(gp.predict(X[i:i + 1])[0]) - float(y[i])))
        return float(np.mean(errs))


def run_arm(oracle: Oracle, mode: str, budget: int, seed: int) -> dict:
    import random
    rng = random.Random(seed)
    pool: List[Dict[str, int]] = []
    for _ in range(4000):
        cfg = samples(rng)
        if legal(cfg) is None and cfg not in pool:
            pool.append(cfg)
    rng.shuffle(pool)

    seen: List[Dict[str, int]] = []
    curve: List[float] = []
    sur = Surrogate(seed)
    best = float("inf")
    while len(seen) < budget:
        if mode == "random" or len(seen) < 3:
            cfg = next(c for c in pool if c not in seen)
        else:
            rest = [c for c in pool if c not in seen]
            cfg = sur.propose(rest, best)
        res = oracle(cfg)
        if not res.get("ok") or not res["exact"]:
            # a build that is not bit exact scores worse than any build that is, but the
            # penalty is bounded so one outlier cannot wreck the surrogate's scaling
            score = 2.0 * 5082.0
        else:
            score = res["cycles"]
        seen.append(cfg)
        sur.X.append(encode(cfg))
        sur.y.append(score)
        best = min(best, score)
        curve.append(best)
    return dict(mode=mode, seed=seed, curve=curve, best=best,
                loo_error=sur.leave_one_out(), evaluated=seen)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="hardware in the loop, v1")
    ap.add_argument("--budget", type=int, default=8, help="RTL evaluations per arm")
    ap.add_argument("--seeds", type=int, default=3)
    args = ap.parse_args(argv)

    os.environ["PATH"] = (os.path.expanduser("~/.cache/eda/oss-cad-suite/bin") + ":"
                          + os.environ.get("PATH", ""))
    t0 = time.time()
    oracle = Oracle(screen_images=8)
    print("  the oracle is the RTL: eight held out digits per proposal")

    arms = {}
    for mode in ("random", "gp"):
        runs = []
        for seed in range(args.seeds):
            r = run_arm(oracle, mode, args.budget, seed)
            runs.append(r)
            print(f"    {mode:6s} seed {seed}: best {r['best']:.0f} cycles after "
                  f"{len(r['curve'])} proposals, surrogate LOO error {r['loo_error']:.0f}")
        arms[mode] = runs

    def summary(mode):
        bests = [r["best"] for r in arms[mode]]
        first = [next((i + 1 for i, v in enumerate(r["curve"]) if v == r["best"]), len(r["curve"]))
                 for r in arms[mode]]
        return dict(best_mean=sum(bests) / len(bests),
                    best_median=sorted(bests)[len(bests) // 2],
                    found_at_mean=sum(first) / len(first),
                    loo_error_mean=sum(r["loo_error"] for r in arms[mode]) / len(arms[mode]))

    s_rand, s_gp = summary("random"), summary("gp")
    report = {
        "milestone": "M4",
        "what": "hardware in the loop: surrogate proposes, RTL decides",
        "space": SPACE,
        "legality": [{"switch": k, "evidence": v} for k, v in LEGALITY],
        "budget_rtl_runs_per_arm": args.budget,
        "seeds": args.seeds,
        "screen_images": 8,
        "arms": arms,
        "measured_table": sorted(
            ({"config": json.loads(k), **{kk: vv for kk, vv in v.items() if kk != "reason"}}
             for k, v in oracle.cache.items()),
            key=lambda r: (not r.get("ok"), r.get("cycles", 1e9))),
        "summary": {"random": s_rand, "gp": s_gp},
        "rtl_runs_spent": oracle.runs,
        "wall_s": round(time.time() - t0, 1),
        "oracle": "Icarus simulation of npu_top, every layer against the integer reference",
    }
    out = os.path.join(ROOT, "reports", "hil_loop.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"  best found: random {s_rand['best_mean']:.0f} at {s_rand['found_at_mean']:.1f} "
          f"proposals, gp {s_gp['best_mean']:.0f} at {s_gp['found_at_mean']:.1f}")
    print(f"  surrogate leave one out error: random arm {s_rand['loo_error_mean']:.0f}, "
          f"gp arm {s_gp['loo_error_mean']:.0f} cycles")
    print(f"  {oracle.runs} distinct RTL runs, {report['wall_s']} s")
    print(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
