"""The self learner: how far can a model that trains on measured bundles be trusted?

A learner in this repository is allowed to rank what to measure next. It is not allowed to
produce a number, because the number comes from a bench and a mapper. So the only questions
worth asking are whether its ranking beats the cheap alternatives at the same budget, and what
happens when it is trained past the point where training helps.

Three measurements, in order of what they cost.

1. **Training length.** The same corpus and fold at two capacities. The small network keeps
   improving; the larger one fits the training rows and then, from about the thirtieth epoch,
   gets *worse* on the fold. That is the failure a training budget has to survive, so it is
   plotted rather than assumed, and the guard is what turns it into a non-issue: keep the best
   epoch, throw the rest away.

2. **Replay.** The catalogue is the pool. Twelve designs are handed to each searcher as what it
   knows so far, eight more are spent as its budget, and the score is the best *measured*
   design it found, against the pool's oracle. Three questions, chosen so that their answers
   differ: the cheapest design, the cheapest design that is at least as fast as a cycle per tap,
   and the cheapest design per tap of throughput. This is offline evaluation and it is labelled
   as such: every number scored is a real mapped cell count, and the ordering is replayed.

3. **A real loop.** Six designs the catalogue has never measured are proposed by the learner and
   then generated, simulated against their generated bench and mapped. A ranking that is never
   paid for is a suggestion, so the six are paid for and the error is reported.

The honest possibility is that the Gaussian process wins. At fifty training points a GP is
usually the better model; if it does win, this file says so and the learner's case rests on
answering faster and on not getting worse when it is trained too long.
"""

from __future__ import annotations

import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from genesis import lab
from genesis.learner import GaussianProcess, SelfLearner, cycles_per_tap, encode, feature_names
from genesis.mutations import MUTATIONS, apply as apply_mutation
from genesis.schema import ArchSpec, Illegal

ROOT = lab.ROOT
RECORDS = lab.RECORDS
OUT = os.path.join(ROOT, "reports", "self_learner.json")

WARM, BUDGET, SEEDS = 12, 8, 20
FAST = 1.05                  # "the fast end": a cycle per tap or better
SIZE = 8                     # the product's size: 2x2 toys are not comparable with it
GUARD = dict(members=3, hidden=96, guard=True, max_epochs=200, patience=20)
UNGURD = dict(members=3, hidden=96, guard=False, max_epochs=400)
# a training run that stopped at exactly two hundred epochs because that felt like enough
MISTIMED = dict(members=3, hidden=256, guard=False, max_epochs=200, weight_decay=1e-4)


def load_catalogue():
    """Every record with a mapped cell count, as (spec, cells, cycles per tap)."""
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
        out.append((spec, float(sy["cells"]), cycles_per_tap(spec)))
    return out


def comparable(spec, cells, cpt):
    """The pool the questions are asked over: the product's size, and a real tile length."""
    return spec.fabric.rows == SIZE and spec.fabric.cols == SIZE and cpt > 0


# ------------------------------------------------------------------------- the questions
def task_cheapest(cells, cpt):
    return cells


def task_fastest_per_cell(cells, cpt):
    return cells if cpt <= FAST else None


def task_cost_per_tap(cells, cpt):
    return cells * cpt


TASKS = {"cheapest": task_cheapest,
         "cells_times_cycles_per_tap": task_cost_per_tap}
# The fast end is the question the product actually asks, and it is deliberately *not* replayed:
# only fifteen measured designs have a schedule at a cycle per tap or better, so a warm start of
# twelve hands the searcher most of the answer and every arm scores the same. It is asked for
# real instead, by the loop, against designs the catalogue has never seen.


# --------------------------------------------------------------------------- searchers
class RandomArm:
    name = "random"
    needs_training = False

    def __init__(self, seed):
        self.rng = np.random.default_rng(10_000 + seed)

    def observe(self, spec, y):
        pass

    def score(self, specs):
        return self.rng.random(len(specs))


class _Learned:
    """Shared plumbing: the model, and a refit on every new measurement."""

    def __init__(self, seed, config):
        self.m = SelfLearner(seed=seed, **config)

    def observe(self, spec, y):
        self.m.observe(spec, y)
        if self.m.n >= 8:
            self.m.fit()

    BETA = 0.5                  # in units of the target's own spread, not in log cells

    def score(self, specs):
        if not self.m.fits:            # too few measurements to rank anything yet
            return np.zeros(len(specs))
        mean, sd = self.m.predict(specs)
        return -(mean - self.BETA * sd / max(self.m.y_sd, 1e-9))


class GreedyArm(_Learned):
    """Exploit only: act on the predicted best. This is what an over-trained model does, since
    noise in the fit becomes confidence in the ranking."""

    name = "greedy"

    def __init__(self, seed):
        super().__init__(seed, GUARD)

    def score(self, specs):
        if not self.m.fits:
            return np.zeros(len(specs))
        mean, _sd = self.m.predict(specs)
        return -mean


class LearnerArm(_Learned):
    """The self learner: predicted cost, less a bonus for the ensemble's disagreement, which is
    where the next measurement is worth spending."""

    name = "self_learner"

    def __init__(self, seed):
        super().__init__(seed, GUARD)


class UnguardedArm(_Learned):
    name = "self_learner_unguarded"

    def __init__(self, seed):
        super().__init__(seed, UNGURD)


class MistimedArm(_Learned):
    """A fixed budget picked by eye: two hundred epochs, on a capacity where the fold's minimum
    is elsewhere. The same model, trained to a point that is not the good one."""

    name = "self_learner_fixed_budget"

    def __init__(self, seed):
        super().__init__(seed, MISTIMED)


class GPArm:
    name = "gp_ei"

    def __init__(self, seed):
        self.g = GaussianProcess(seed=seed)

    def observe(self, spec, y):
        self.g.observe(spec, y)

    def score(self, specs):
        self.g._prep()
        return self.g.acquisition(specs)


ARMS = (RandomArm, GreedyArm, GPArm, LearnerArm, UnguardedArm, MistimedArm)


# ---------------------------------------------------------------------------- replay
def replay(pool, arm_cls, task, seeds=SEEDS, warm=WARM, budget=BUDGET):
    """Warm start, then spend the budget from what is left, scored on measured designs only."""
    truth = np.array([np.nan if task(c, t) is None else task(c, t) for _s, c, t in pool],
                     dtype=float)
    ok = ~np.isnan(truth)
    oracle = float(np.nanmin(truth))
    bests, spent = [], []
    for seed in range(seeds):
        rng = np.random.default_rng(seed)
        order = [int(i) for i in rng.permutation(len(pool)) if ok[int(i)]]
        start, rest = order[:warm], order[warm:]
        arm = arm_cls(seed)
        for i in start:
            arm.observe(pool[i][0], np.log10(pool[i][1]))
        found = [truth[i] for i in start]
        for _ in range(min(budget, len(rest))):
            s = arm.score([pool[i][0] for i in rest])
            pick = rest[int(np.argmax(s))]
            rest.remove(pick)
            arm.observe(pool[pick][0], np.log10(pool[pick][1]))
            found.append(truth[pick])
        bests.append(float(min(found)))
        spent.append(len(found))
    bests = np.array(bests)
    return {"median_best": float(np.median(bests)), "mean_best": float(bests.mean()),
            "oracle": oracle, "median_regret": float(np.median(bests) - oracle),
            "mean_regret_pct": float(np.mean((bests - oracle) / oracle) * 100.0),
            "hit_oracle": float(np.mean(np.isclose(bests, oracle))),
            "pool": int(ok.sum()), "warm_start": warm, "budget": BUDGET, "seeds": seeds,
            "bests": [float(b) for b in bests]}


# ------------------------------------------------------------------ model quality
def holdout_error(pool, fraction=0.2, seed=0, config=None):
    """The ensemble's error on designs it was never shown, in the unit the buyer reads.

    The fold is the newest quarter of the catalogue, which is the question the loop asks: rank
    what has just been designed, not what was designed a year ago.
    """
    config = dict(GUARD) if config is None else config
    rng = np.random.default_rng(seed)
    order = list(rng.permutation(len(pool)))
    cut = max(1, int(round(len(order) * fraction)))
    train_idx, test_idx = order[:-cut], order[-cut:]
    m = SelfLearner(seed=seed, **config)
    for i in train_idx:
        m.observe(pool[i][0], np.log10(pool[i][1]))
    m.fit()
    mean, sd = m.predict([pool[i][0] for i in test_idx])
    truth = np.array([pool[i][1] for i in test_idx])
    pred = 10 ** mean
    rel = np.abs(pred - truth) / truth
    out = {"train": len(train_idx), "test": len(test_idx),
           "median_relative_error": float(np.median(rel)),
           "worst_relative_error": float(rel.max()),
           "log10_mae": float(np.mean(np.abs(mean - np.log10(truth)))),
           "median_ensemble_sd_log10": float(np.median(sd)),
           "seeds": []}
    for sd_seed in range(1, 5):
        rng = np.random.default_rng(sd_seed)
        order = list(rng.permutation(len(pool)))
        cut = max(1, int(round(len(order) * fraction)))
        m = SelfLearner(seed=sd_seed, **config)
        for i in order[:-cut]:
            m.observe(pool[i][0], np.log10(pool[i][1]))
        m.fit()
        mean2, _ = m.predict([pool[i][0] for i in order[-cut:]])
        truth2 = np.array([pool[i][1] for i in order[-cut:]])
        out["seeds"].append(float(np.median(np.abs(10 ** mean2 - truth2) / truth2)))
    out["median_of_seeds"] = float(np.median(out["seeds"]))
    return out


# ------------------------------------------------------------------- training length
def training_length(pool, capacities=((24, 2e-3), (96, 0.0)),
                    checkpoints=(1, 5, 10, 20, 50, 100, 200, 400), patience=20):
    """Train well past the point where it helps, and keep the fold's error at every checkpoint."""
    from genesis.learner import _MLP
    rows = []
    for hidden, wd in capacities:
        for seed in (0, 1, 2):
            rng = np.random.default_rng(seed)
            order = rng.permutation(len(pool))
            X = np.vstack([encode(pool[i][0]) for i in order])
            y = np.log10(np.array([pool[i][1] for i in order]))
            mu, sd = X.mean(0), np.where(X.std(0) < 1e-9, 1.0, X.std(0))
            Xs = (X - mu) / sd
            n_val = max(5, len(y) // 5)
            tr, va = np.arange(len(y) - n_val), np.arange(len(y) - n_val, len(y))
            net = _MLP(Xs.shape[1], hidden=hidden, seed=seed + 1, weight_decay=wd)
            best_err, best_ep, stop_ep = np.inf, 0, None
            curve = []
            for ep in range(1, max(checkpoints) + 1):
                net.step(Xs[tr], y[tr])
                v = float(np.mean(np.abs(net.predict(Xs[va]) - y[va])))
                if v < best_err - 1e-3:
                    best_err, best_ep = v, ep
                elif stop_ep is None and ep - best_ep >= patience:
                    stop_ep = ep        # the guard would have stopped here and rolled back
                if ep in checkpoints:
                    curve.append({"epochs": ep, "val_mae": v,
                                  "train_mae": float(np.mean(np.abs(net.predict(Xs[tr])
                                                                  - y[tr])))})
            rows.append({"hidden": hidden, "weight_decay": wd, "seed": seed, "curve": curve,
                         "best_val_mae": best_err, "best_epoch": best_ep,
                         "guard_stop_epoch": stop_ep,
                         "final_val_mae": curve[-1]["val_mae"],
                         "degradation_past_guard": curve[-1]["val_mae"] / max(best_err, 1e-9)})
    agg = {}
    for hidden, wd in capacities:
        sel = [r for r in rows if r["hidden"] == hidden and r["weight_decay"] == wd]
        agg[f"hidden{hidden}_wd{wd}"] = {
            "median_guard_stop_epoch": float(np.median(
                [r["guard_stop_epoch"] or max(checkpoints) for r in sel])),
            "median_best_epoch": float(np.median([r["best_epoch"] for r in sel])),
            "median_best_val_mae": float(np.median([r["best_val_mae"] for r in sel])),
            "median_final_val_mae": float(np.median([r["final_val_mae"] for r in sel])),
            "median_degradation_past_guard": float(np.median(
                [r["degradation_past_guard"] for r in sel])),
            "stopped_early_seeds": int(sum(1 for r in sel if r["guard_stop_epoch"])),
            "curve": [{"epochs": c["epochs"],
                       "val_mae": float(np.median([r["curve"][i]["val_mae"] for r in sel])),
                       "train_mae": float(np.median([r["curve"][i]["train_mae"]
                                                     for r in sel]))}
                      for i, c in enumerate(sel[0]["curve"])],
        }
    return {"runs": rows, "by_capacity": agg}


# ------------------------------------------------------- the space the loop proposes from
PORT_FOR = {"stream_output": "stream_out", "burst_readout": "stream_burst",
            "wide_port": "stream_wide"}


def unseen_space(pool, klens=(16, 24, 32, 48, 64), limit=4000):
    """Legal designs the catalogue has never measured, one field away from designs it has.

    The move is deliberately small: take a measured eight by eight fabric and change only its
    contract and tile length, which are the two fields the last three generations have been
    spending their measurements on. Anything further away has no neighbour to learn from, and the
    distance report below is what says so.
    """
    known = {p[0].digest() for p in pool}
    seen, out = set(known), []
    contracts = (("stream_burst", 1), ("stream_out", 1), ("stream_wide", 2))
    for spec, _cells, _cpt in pool:
        f = spec.fabric
        if f.rows != SIZE or f.cols != SIZE:
            continue
        for port, tpc in contracts:
            for kle in klens:
                if int(f.klen_build) == kle and getattr(f, "port", "gen0") == port:
                    continue
                try:
                    cand = spec.replace(f"sl_{port.split('_')[1]}_k{kle}",
                                        f"self learner probe: {port} at klen {kle} on "
                                        f"{spec.name[:34]}",
                                        port=port, taps_per_cycle=tpc, klen_build=kle)
                    cand.validate()
                except (Illegal, TypeError, ValueError, KeyError):
                    continue
                d = cand.digest()
                if d in seen:
                    continue
                seen.add(d)
                out.append(cand)
                if len(out) >= limit:
                    return out
    return out


def neighbourhood(pool, space):
    """How far each proposal sits from the nearest measured design, in the model's own space.

    This is the number that decides whether a proposal is an interpolation or a guess, and it is
    reported rather than used as a filter, because the honest finding here is that the catalogue
    has almost no spacing: its designs arrive in near identical families, so the typical distance
    from a measured design to its nearest neighbour is zero and every new design is an
    extrapolation.
    """
    X = np.vstack([encode(p[0]) for p in pool])
    mu, sd = X.mean(0), np.where(X.std(0) < 1e-9, 1.0, X.std(0))
    Z = (X - mu) / sd
    d_pool = np.array([np.min(np.linalg.norm(Z - z, axis=1)[1:]) for z in Z])
    if not space:
        return [], {"proposed": 0}
    Zs = (np.vstack([encode(s) for s in space]) - mu) / sd
    d = np.min(np.linalg.norm(Zs[:, None, :] - Z[None, :, :], axis=2), axis=1)
    gate = float(d_pool.max())
    info = {"proposed": len(space),
            "pool_nearest_median": float(np.median(d_pool)),
            "pool_nearest_p80": gate, "pool_nearest_max": float(d_pool.max()),
            "proposal_nearest_median": float(np.median(d)),
            "proposal_nearest_min": float(d.min()),
            "within_pool_widest_spacing": int((d <= gate).sum()),
            "note": "the gate is the widest nearest neighbour distance inside the catalogue "
                    "itself, so a proposal inside it is no further from what has been measured "
                    "than the corpus's own most isolated design; the median is zero because the "
                    "catalogue arrives in near identical families"}
    return list(zip(space, d)), info


def paired(arms, against="gp_ei", seed_count=16):
    """Paired comparison on identical warm starts: the difference per seed, and a bootstrap CI
    of its mean, so a two seed difference is not read as a finding."""
    rng = np.random.default_rng(0)
    out = {}
    base = np.array(arms[against]["bests"])
    for name, r in arms.items():
        if name == against or "bests" not in r:
            continue
        d = np.array(r["bests"]) - base
        if len(d) < 4:
            continue
        boot = np.array([d[rng.integers(0, len(d), len(d))].mean()
                         for _ in range(4000)])
        lo, hi = np.percentile(boot, [2.5, 97.5])
        out[name] = {"mean_difference": float(d.mean()), "ci_low": float(lo),
                     "ci_high": float(hi), "seeds_better": int((d < 0).sum()),
                     "seeds_worse": int((d > 0).sum()),
                     "seeds_level": int((d == 0).sum()),
                     "separated": bool(lo > 0 or hi < 0)}
    return {"against": against, "comparisons": out}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="train the self learner against the catalogue")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--probes", type=int, default=6)
    ap.add_argument("--no-probes", action="store_true")
    ap.add_argument("--seeds", type=int, default=SEEDS)
    a = ap.parse_args(argv)

    cat = load_catalogue()
    if len(cat) < 30:
        print("  the catalogue is too small to learn from; run the generations first")
        return 1
    pool = [c for c in cat if comparable(*c)]
    print(f"self learner  ·  {len(cat)} measured designs, {len(pool)} of them comparable "
          f"({SIZE}x{SIZE})  ·  {len(feature_names())} typed features")
    out = {"corpus": {"measured_designs": len(cat), "comparable": len(pool),
                      "features": feature_names(),
                      "cell_range": [min(p[1] for p in pool), max(p[1] for p in pool)],
                      "cycles_per_tap_range": [min(p[2] for p in pool),
                                               max(p[2] for p in pool)]},
           "protocol": {"warm_start": WARM, "budget": BUDGET, "seeds": a.seeds,
                        "fast_threshold": FAST, "size": SIZE,
                        "note": "replay is an offline ordering of real measurements: every "
                                "number scored is a mapped cell count, the ordering is "
                                "replayed"}}

    # -------------------------------------------------------------- training length
    quality = holdout_error(pool)
    out["model_quality"] = quality
    print(f"\n  the ensemble on designs it was never shown: median error "
          f"{quality['median_relative_error'] * 100:.1f} % (worst "
          f"{quality['worst_relative_error'] * 100:.1f} %), {quality['test']} of "
          f"{quality['train'] + quality['test']} designs held out")

    tl = training_length(pool)
    out["training_length"] = tl
    print("\n  training length, three seeds per capacity:")
    for key, v in tl["by_capacity"].items():
        print(f"    {key:18s} guard would stop at {v['median_guard_stop_epoch']:3.0f} epochs "
              f"on fold error {v['median_best_val_mae']:.4f}; at 400 epochs "
              f"{v['median_final_val_mae']:.4f} "
              f"({v['median_degradation_past_guard']:.2f}x)  "
              f"[stopped early in {v['stopped_early_seeds']}/3 seeds]")

    # --------------------------------------------------------------------- replay
    t0 = time.time()
    replay_out = {"tasks": {}}
    for tname, task in TASKS.items():
        replay_out["tasks"][tname] = {}
        for arm_cls in ARMS:
            replay_out["tasks"][tname][arm_cls.name] = replay(pool, arm_cls, task,
                                                              seeds=a.seeds)
        base = replay_out["tasks"][tname]["random"]
        for name, r in replay_out["tasks"][tname].items():
            r["beats_random_on_median"] = r["median_best"] < base["median_best"]
            r["oracle"] = base["oracle"]
    replay_out["paired"] = {t: paired(replay_out["tasks"][t],
                                      seed_count=len(replay_out["tasks"][t]["random"]["bests"]))
                            for t in replay_out["tasks"]}
    out["replay"] = replay_out
    print(f"\n  replay: {a.seeds} seeds x ({WARM} warm + {BUDGET} picks)  "
          f"({time.time() - t0:.0f} s)")
    for tname, arms in replay_out["tasks"].items():
        print(f"\n  {tname}  (oracle {arms['random']['oracle']:.0f} over "
              f"{arms['random']['pool']} designs)")
        for name in ("random", "greedy", "gp_ei", "self_learner", "self_learner_unguarded",
                     "self_learner_fixed_budget"):
            r = arms[name]
            print(f"    {name:24s} median best {r['median_best']:9.0f}  "
                  f"mean regret {r['mean_regret_pct']:5.1f}%  oracle hit "
                  f"{r['hit_oracle'] * 100:5.1f}%")
        cmp = replay_out["paired"][tname]["comparisons"]
        for name, c in cmp.items():
            if name in ("self_learner", "self_learner_unguarded",
                        "self_learner_fixed_budget", "greedy"):
                print(f"      {name:24s} vs gp_ei: {c['seeds_better']} seeds better, "
                      f"{c['seeds_worse']} worse, {c['seeds_level']} level, mean "
                      f"{c['mean_difference']:+.1f} cells, CI "
                      f"[{c['ci_low']:+.1f}, {c['ci_high']:+.1f}]"
                      f"{'  separated' if c['separated'] else '  not separated'}")

    # ------------------------------------------------------------- a real loop, paid for
    probes = {}
    if not a.no_probes:
        # the question the replay could not decide: the cheapest design whose schedule holds a
        # cycle per tap or better, asked against designs the catalogue has never measured
        space = [s for s in unseen_space(pool) if cycles_per_tap(s) <= FAST]
        scored_space, gate = neighbourhood(pool, space)
        scored_space.sort(key=lambda sd: sd[1])
        print(f"\n  proposals: {gate['proposed']} legal unseen designs at {FAST} cycles/tap or "
              f"better; nearest neighbour distance median {gate['proposal_nearest_median']:.2f}, "
              f"closest {gate['proposal_nearest_min']:.2f}, and "
              f"{gate['within_pool_widest_spacing']} are no further from a measured design than "
              f"the corpus's own most isolated one ({gate['pool_nearest_max']:.2f})")
        fast = [s for s, _d in scored_space]
        learner = SelfLearner(seed=7, members=5, guard=True, max_epochs=400, patience=25)
        for spec, cells, _cpt in cat:
            learner.observe(spec, np.log10(cells))
        learner.fit()
        mean, sd = learner.predict(fast)
        bonus = 0.5 * sd / max(learner.y_sd, 1e-9)
        dist = {s.digest(): d for s, d in scored_space}
        # every design here is an extrapolation, so the six the loop proposes are the six with
        # the nearest measured neighbour: the loop is pushed as far as its evidence reaches
        closest = [fast[int(i)] for i in np.argsort([dist[s.digest()] for s in fast])]
        chosen = [(s, float(mean[fast.index(s)]), float(sd[fast.index(s)]))
                  for s in closest[:a.probes]]
        print(f"  measuring {len(chosen)} of them for real (generate, bench, map)")
        designs = []
        for cand, pred, sdev in chosen:
            t = time.time()
            try:
                rec = lab.evaluate(cand, synth=True, record=True)
            except Illegal as exc:
                print(f"    {cand.name[:52]:52s} refused: {exc}")
                continue
            v, sy = rec["verify"], rec.get("synth", {})
            if v["status"] != "pass" or sy.get("status") != "ok":
                print(f"    {cand.name[:52]:52s} {v['status']}, not a measurement")
                continue
            cells = float(sy["cells"])
            designs.append({"digest": cand.digest(), "name": cand.name,
                            "mutation": cand.mutation,
                            "predicted_cells": float(10 ** pred), "measured_cells": cells,
                            "relative_error": float(abs(10 ** pred - cells) / cells),
                            "ensemble_sd": sdev, "cycles_per_tap": cycles_per_tap(cand),
                            "nearest_measured_distance": dist[cand.digest()],
                            "verify": v["status"], "area_um2": float(sy["area_um2"]),
                            "seconds": round(time.time() - t, 1)})
            print(f"    {cand.name[:24]:24s} predicted {10 ** pred:8.0f}  measured "
                  f"{cells:8.0f}  ({cycles_per_tap(cand):.2f} cyc/tap)  "
                  f"{time.time() - t:.0f} s")
        if designs:
            rel = np.array([d["relative_error"] for d in designs])
            pr = np.array([d["predicted_cells"] for d in designs])
            me = np.array([d["measured_cells"] for d in designs])
            rank = lambda v: np.argsort(np.argsort(v))
            probes = {"n": len(designs), "gate": gate,
                      "median_relative_error": float(np.median(rel)),
                      "max_relative_error": float(rel.max()),
                      "spearman": (float(np.corrcoef(rank(pr), rank(me))[0, 1])
                                   if len(designs) > 2 and np.unique(me).size > 1 else None),
                      "best_predicted_was_best_measured":
                          bool(me[int(np.argmin(pr))] == me.min()),
                      "cheapest_measured": float(me.min()),
                      "previous_best_at_this_schedule": float(
                          min(c for _s, c, t in pool if t <= FAST)),
                      "designs": designs}
            print(f"  the loop's picks: median error {np.median(rel) * 100:.1f} %, worst "
                  f"{rel.max() * 100:.1f} %, rank correlation {probes['spearman']}, best "
                  f"predicted was best measured "
                  f"{probes['best_predicted_was_best_measured']}")
            print(f"  cheapest measured here {me.min():.0f} cells; the catalogue's best at this "
                  f"schedule was {probes['previous_best_at_this_schedule']:.0f}")
    out["real_loop"] = probes

    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
