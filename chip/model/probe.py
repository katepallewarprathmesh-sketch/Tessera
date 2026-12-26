#!/usr/bin/env python3
"""
probe.py -- cycle-accurate software model of chip/rtl/systolic_array.v

It reproduces the exact dataflow of the RTL:
    PE(i,j) performs its k-th MAC on cycle (k + i + j)
and therefore:
  * proves the arithmetic (C == A @ B for random signed INT8 tiles),
  * reproduces the exact cycle count (3N-2) the hardware will show,
  * lets us compute utilisation / throughput / energy without a Verilog sim.

Run:  python3 model/probe.py
"""
import numpy as np

W, ACCW = 8, 32


def simulate(A, B, trace=False):
    """Bit-exact model of the array. Returns (C, cycles, mac_events)."""
    N = A.shape[0]
    acc = np.zeros((N, N), dtype=np.int64)
    events = []                      # (cycle, i, j, k, a, b, partial)
    for c in range(3 * N - 2):        # one iteration == one clock cycle
        for i in range(N):
            for j in range(N):
                k = c - i - j
                if 0 <= k < N:
                    a, b = int(A[i, k]), int(B[k, j])
                    acc[i, j] += a * b
                    if trace:
                        events.append((c, i, j, k, a, b, int(acc[i, j])))
    return acc, 3 * N - 2, events


def check(N=8, seed=0):
    rng = np.random.default_rng(seed)
    A = rng.integers(-128, 128, (N, N), dtype=np.int64)
    B = rng.integers(-128, 128, (N, N), dtype=np.int64)
    C, cyc, _ = simulate(A, B)
    ok = np.array_equal(C, A @ B)
    assert ok, "dataflow mismatch vs reference matmul"
    return ok, cyc


def stats(N, ghz=1.0):
    lat = 3 * N - 2
    macs = N ** 3
    util = macs / (N * N * lat)          # fraction of PE-cycles doing real work
    ops = 2 * macs                       # MAC = 2 ops (mul + add)
    peak = N * N * 2 * ghz * 1e-3        # TOPS, array full
    eff = peak * util                    # TOPS, incl. fill/drain
    # a scalar core doing 1 MAC/cycle needs N^3 cycles for the same tile
    speedup = macs / lat
    # memory traffic: naive Needs 2 loads/MAC; systolic loads each operand once
    traffic_naive = 2 * N ** 3
    traffic_sys = 2 * N * N
    return dict(N=N, lat=lat, macs=macs, util=util, peak=peak, eff=eff,
                speedup=speedup, traffic_cut=traffic_naive / traffic_sys)


if __name__ == "__main__":
    ok, cyc = check(8)
    print(f"dataflow check  : C == A@B for 8x8 INT8 tile -> {ok}")
    print(f"cycle count     : {cyc} cycles for 512 MACs\n")
    print(f"{'array':>7} {'cycles':>7} {'MACs':>7} {'busy':>7} "
          f"{'peak TOPS':>10} {'eff TOPS':>9} {'vs scalar':>10} {'traffic':>8}")
    for N in (4, 8, 16, 32, 64, 128, 256):
        s = stats(N, ghz=1.0)
        print(f"{N:>3}x{N:<3} {s['lat']:>7} {s['macs']:>7} "
              f"{s['util']*100:>6.0f}% {s['peak']:>10.3f} {s['eff']:>9.3f} "
              f"{s['speedup']:>9.1f}x {s['traffic_cut']:>7.0f}x")
    # sanity check against a real part: TPU v1 = 256x256 INT8 array @ 700 MHz
    t = stats(256, ghz=0.7)
    print(f"\n256x256 @ 700 MHz peak = {t['peak']:.1f} TOPS  "
          f"(Google TPU v1 was specified at 92 TOPS INT8)")
