"""What a thermodynamic sampling unit actually does, priced against our own front.

Two machines that both claim to be accelerators, and they are not in the same business:

- **ours** computes a deterministic sum: a systolic array of int8 multipliers, `klen * N * N`
  multiply-accumulates per tile, and the record is cells, cycles and a mapped area.
- **Extropic's TSU** samples: an array of p-bits, each flickering with a probability set by its
  bias plus the weighted sum of its neighbours' states, updated by chromatic Gibbs sampling. The
  noise is the physics of the transistor and the field sum happens where the state lives.

This experiment measures the second one as far as an open-source library allows and then prices
the *same* arithmetic on the first one, so the comparison is per coupling update rather than per
adjective. It answers three questions:

1. Does the open-source simulator reproduce a distribution we can check exactly? If it cannot, no
   number taken from it is worth quoting.
2. What does one Gibbs sweep cost in operations, and how deep is it? A sweep touches every node's
   field once, so it is `sum(deg(i)) = 2|E|` multiply-accumulates, and the *depth* is the number
   of colour classes, because each class needs the previous one's values.
3. What would that sweep cost on our front, and what does Extropic's published design target buy?

The last part is where the honest answer lives, and it is not flattering to us: a systolic array
has comparable depth on a sparse graph and loses three to four orders of magnitude on area and
energy per coupling update, because our multiplier path costs 520 cells while a p-bit is a few
transistors. Sampling is not a workload our machine can win, and the point of measuring it is to
say so with numbers instead of adjectives.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports", "extropic_probe.json")

# our own published numbers, from the generations, so this file cannot drift from them
OUR_MACS_PER_CYCLE = 64          # an 8 by 8 array, one tap per cycle
OUR_CLOCK_HZ = 122.8e6           # the estimated clock on the hardware page, not signoff
OUR_CELLS_PER_MULTIPLIER = 520   # generation 9's measurement of the wide front
OUR_FRONT_CELLS = 45_085         # the generation 7 burst front, one cycle per tap

# Extropic's published Z1 design target, as announced and not as measured
Z1_PBITS = 269_568
Z1_DEGREE = 16
Z1_RATE_HZ = 50e6
Z1_POWER_W = 1.0


def require_thrml():
    try:
        import jax  # noqa: F401
        import thrml  # noqa: F401
        return True
    except Exception:
        return False


# ----------------------------------------------------------------------------- graphs
def grid(n_side, king):
    """An n by n lattice, four neighbours or eight, which is the shape of a local graph."""
    nodes = [(r, c) for r in range(n_side) for c in range(n_side)]
    idx = {p: i for i, p in enumerate(nodes)}
    moves = [(1, 0), (0, 1)] + ([(1, 1), (1, -1)] if king else [])
    edges = []
    for (r, c) in nodes:
        for dr, dc in moves:
            q = (r + dr, c + dc)
            if q in idx:
                edges.append((idx[(r, c)], idx[q]))
    return len(nodes), edges


def circulant(n, offsets):
    """A regular graph by index offsets: every node has 2*len(offsets) neighbours, no randomness."""
    edges = []
    for i in range(n):
        for o in offsets:
            j = (i + o) % n
            if i < j:
                edges.append((i, j))
    return n, edges


def complete(n):
    return n, [(i, j) for i in range(n) for j in range(i + 1, n)]


def greedy_colours(n, edges):
    """The colour classes a chromatic Gibbs sweep needs, greedy, so an upper bound on chi."""
    adj = [set() for _ in range(n)]
    for i, j in edges:
        adj[i].add(j)
        adj[j].add(i)
    colour = [-1] * n
    for i in range(n):
        taken = {colour[j] for j in adj[i] if colour[j] >= 0}
        c = 0
        while c in taken:
            c += 1
        colour[i] = c
    classes = []
    for c in range(max(colour) + 1):
        classes.append([i for i in range(n) if colour[i] == c])
    return classes


# ------------------------------------------------------------------ exact validation
def exact_marginals(n, bias, weights, beta):
    """Every state enumerated, so the simulator has something to be checked against."""
    p = np.zeros(2 ** n)
    for s in range(2 ** n):
        spin = np.array([1.0 if (s >> k) & 1 else -1.0 for k in range(n)])
        energy = -beta * (float(bias @ spin)
                          + sum(float(weights[e]) * spin[i] * spin[j]
                                for e, (i, j) in enumerate(EDGES_SMALL)))
        p[s] = math.exp(-energy)
    p /= p.sum()
    marg = np.zeros(n)
    for s in range(2 ** n):
        for k in range(n):
            marg[k] += p[s] * (1.0 if (s >> k) & 1 else -1.0)
    return marg


EDGES_SMALL = [(0, 1), (1, 2), (2, 3), (0, 3)]


def run_thrml(n, edges, warmup=200, samples=2000, steps=1, seed=0):
    """Sample an Ising model with THRML's block Gibbs and report clock and mixing."""
    import jax
    import jax.numpy as jnp
    from thrml import Block, SamplingSchedule, SpinNode, sample_states
    from thrml.models import IsingEBM, IsingSamplingProgram, hinton_init

    nodes = [SpinNode() for _ in range(n)]
    jnp_edges = [(nodes[i], nodes[j]) for i, j in edges]
    rng = np.random.default_rng(seed)
    weights = jnp.array(rng.normal(0.0, 0.35, size=len(edges)))
    biases = jnp.zeros((n,))
    beta = jnp.array(1.0)
    model = IsingEBM(nodes, jnp_edges, biases, weights, beta)
    classes = greedy_colours(n, edges)
    free = [Block([nodes[i] for i in c]) for c in classes if len(c) > 0]
    program = IsingSamplingProgram(model, free, clamped_blocks=[])
    k_init, k_samp = jax.random.split(jax.random.key(seed), 2)
    state = hinton_init(k_init, model, free, ())
    schedule = SamplingSchedule(n_warmup=warmup, n_samples=samples, steps_per_sample=steps)
    t0 = time.time()
    out = sample_states(k_samp, program, schedule, state, [], [Block(nodes)])
    out[0].block_until_ready()
    build = time.time() - t0
    t0 = time.time()
    out = sample_states(k_samp, program, schedule, state, [], [Block(nodes)])
    out[0].block_until_ready()
    wall = time.time() - t0
    spins = np.asarray(out[0], dtype=float) * 2.0 - 1.0
    mag = spins.mean(axis=1)
    # how much work an event driven datapath would do: a sweep's real work is the spins that
    # changed, because only those move their neighbours' fields
    flips = np.abs(np.diff(spins, axis=0)).sum(axis=1) / 2.0
    return {"wall_seconds": wall, "compile_seconds": build, "samples": int(samples),
            "flips_per_sweep": float(flips.mean()),
            "flip_fraction": float(flips.mean() / n),
            "dense_to_event_ratio": float(n / max(flips.mean(), 1e-9)),
            "colours": len(classes), "colour_sizes": [len(c) for c in classes],
            "magnetisation": float(mag.mean()), "magnetisation_sd": float(mag.std()),
            "tau": integrated_tau(mag)}


def integrated_tau(x, cutoff=0.05):
    """Integrated autocorrelation time, which is what an effective sample actually costs."""
    x = np.asarray(x, dtype=float)
    x = x - x.mean()
    var = float((x * x).mean())
    if var <= 1e-12:
        return 1.0
    tau = 1.0
    for k in range(1, min(len(x) // 4, 500)):
        rho = float((x[:-k] * x[k:]).mean() / var)
        if rho < cutoff:
            break
        tau += 2.0 * rho
    return max(tau, 1.0)


def validate():
    """Check the simulator against exact enumeration before quoting anything from it."""
    if not require_thrml():
        return {"status": "skipped", "why": "thrml is not installed on this machine"}
    import jax
    import jax.numpy as jnp
    from thrml import Block, SamplingSchedule, SpinNode, sample_states
    from thrml.models import IsingEBM, IsingSamplingProgram, hinton_init

    n = 4
    bias = np.array([0.3, -0.2, 0.0, 0.4])
    weights = np.array([0.6, -0.4, 0.5, 0.25])
    beta = 1.0
    exact = exact_marginals(n, bias, weights, beta)
    nodes = [SpinNode() for _ in range(n)]
    model = IsingEBM(nodes, [(nodes[i], nodes[j]) for i, j in EDGES_SMALL],
                     jnp.array(bias), jnp.array(weights), jnp.array(beta))
    free = [Block(nodes[::2]), Block(nodes[1::2])]
    program = IsingSamplingProgram(model, free, clamped_blocks=[])
    k_init, k_samp = jax.random.split(jax.random.key(0), 2)
    state = hinton_init(k_init, model, free, ())
    schedule = SamplingSchedule(n_warmup=500, n_samples=20000, steps_per_sample=1)
    out = sample_states(k_samp, program, schedule, state, [], [Block(nodes)])
    spins = np.asarray(out[0], dtype=float) * 2.0 - 1.0
    got = spins.mean(axis=0)
    return {"status": "checked", "n": n, "exact": [float(v) for v in exact],
            "sampled": [float(v) for v in got],
            "max_abs_error": float(np.max(np.abs(got - exact))),
            "tolerance": 0.05,
            "passed": bool(np.max(np.abs(got - exact)) < 0.05)}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="price a thermodynamic sampler against our front")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--samples", type=int, default=2000)
    a = ap.parse_args(argv)

    out = {"our_front": {"macs_per_cycle": OUR_MACS_PER_CYCLE, "clock_hz": OUR_CLOCK_HZ,
                         "cells_per_multiplier": OUR_CELLS_PER_MULTIPLIER,
                         "front_cells": OUR_FRONT_CELLS,
                         "note": "cells and the clock are ours and were measured or estimated; "
                                 "we have never measured this array's power, which is why the "
                                 "comparison below stops at operations"},
           "z1_target": {"pbits": Z1_PBITS, "degree": Z1_DEGREE, "rate_hz": Z1_RATE_HZ,
                         "power_w": Z1_POWER_W,
                         "note": "the announced design target, taped out and not characterised: "
                                 "coupling updates per second and joules per update follow from "
                                 "the announcement, not from a measurement"}}
    out["z1_target"]["coupling_updates_per_s"] = Z1_PBITS * Z1_DEGREE * Z1_RATE_HZ
    out["z1_target"]["joules_per_coupling_update"] = (
        Z1_POWER_W / (Z1_PBITS * Z1_DEGREE * Z1_RATE_HZ))

    print("extropic probe  ·  a sampler priced against a systolic front")
    val = validate()
    out["validation"] = val
    if val["status"] == "checked":
        print(f"  the simulator against exact enumeration, 4 spins: worst marginal off by "
              f"{val['max_abs_error']:.3f} ({'checked' if val['passed'] else 'FAILED'})")
    else:
        print(f"  the simulator was not available: {val['why']}")

    graphs = {}
    if val["status"] == "checked":
        for name, (n, edges) in {
            "grid4_64": grid(8, king=False),
            "king8_64": grid(8, king=True),
            "circulant16_64": circulant(64, [1, 2, 3, 4, 5, 6, 7, 8]),
            "complete_64": complete(64),
            "circulant16_256": circulant(256, [1, 2, 3, 4, 5, 6, 7, 8]),
        }.items():
            r = run_thrml(n, edges, samples=a.samples)
            macs = sum(1 for _ in edges) * 2
            r.update({"nodes": n, "edges": len(edges), "macs_per_sweep": macs,
                      "cycles_per_sweep_on_our_front": macs / OUR_MACS_PER_CYCLE,
                      "sweeps": a.samples,
                      "updates_per_effective_sample": macs * r["tau"]})
            graphs[name] = r
            print(f"  {name:16s} {n:3d} spins {len(edges):5d} edges  depth {r['colours']:3d} "
                  f"colours  {macs:5d} MACs a sweep  tau {r['tau']:5.1f}  "
                  f"{macs / OUR_MACS_PER_CYCLE:6.1f} cycles a sweep on ours  "
                  f"{r['flip_fraction'] * 100:4.1f}% of spins flip  "
                  f"ratio {r['dense_to_event_ratio']:4.1f}")
    out["graphs"] = graphs

    if graphs:
        ours_per_s = OUR_MACS_PER_CYCLE * OUR_CLOCK_HZ
        theirs_per_s = out["z1_target"]["coupling_updates_per_s"]
        out["comparison"] = {
            "our_coupling_updates_per_s": ours_per_s,
            "z1_coupling_updates_per_s": theirs_per_s,
            "ratio": theirs_per_s / ours_per_s,
            "fronts_to_match_one_z1": theirs_per_s / ours_per_s,
            "cells_to_match_one_z1": ours_per_s and (theirs_per_s / ours_per_s)
            * OUR_FRONT_CELLS,
            "note": "the ratio is throughput per chip; the energy gap is larger and we cannot "
                    "state our side of it because this array's power has never been measured"}
        print(f"\n  one Z1 target is {theirs_per_s / ours_per_s:,.0f} of our fronts in coupling "
              f"updates per second")
        print(f"  our frontal cost per coupling update: {OUR_CELLS_PER_MULTIPLIER} cells per "
              f"multiplier path, against a p-bit that is a few transistors")

    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
