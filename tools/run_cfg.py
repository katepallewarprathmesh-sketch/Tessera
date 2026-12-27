#!/usr/bin/env python3
"""Run one whole-network RTL configuration and check it against the integer reference.

    python3 tools/run_cfg.py BANKED DBUF [images] [BANKS] [WRES] [SRAM]

Examples:
    python3 tools/run_cfg.py 0 1 8        # register file path, 8 images
    python3 tools/run_cfg.py 1 1 8 16 1   # ping pong, resident weights, bit exact
    python3 tools/run_cfg.py 1 1 8 16 1 1 # the same on the macro buffer build

This is the single configuration runner used while bringing the memory system up. The
400 image sweeps go through hardware/phase7_rtl.py; this exists because one
configuration in eight seconds is what you want while debugging RTL.
"""
import os
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import chip.model.net_int_ref as R          # noqa: E402
import hardware.rtl_network as H            # noqa: E402

BANKED = int(sys.argv[1]) if len(sys.argv) > 1 else 0
DBUF = int(sys.argv[2]) if len(sys.argv) > 2 else 1
NIMG = int(sys.argv[3]) if len(sys.argv) > 3 else 8
BANKS = int(sys.argv[4]) if len(sys.argv) > 4 else 16
WRES = int(sys.argv[5]) if len(sys.argv) > 5 else 0
SRAM = int(sys.argv[6]) if len(sys.argv) > 6 else 0

c, q = R.load_model()
params = R.fixed_params(c)
X, y, tr, te = R.split()
idx = te[:NIMG]
x = X[idx]
ref = R.int_forward(x, q, c, params)

d = tempfile.mkdtemp()
H.build_inputs(R, x, q, params, d)
cmd = ["iverilog", "-g2012", "-o", os.path.join(d, "net.vvp"),
       "-P", f"tb_network.BANKED={BANKED}",
       "-P", f"tb_network.DBUF={DBUF}",
       "-P", f"tb_network.BANKS={BANKS}", "-P", f"tb_network.WRES={WRES}", "-P", f"tb_network.SRAM={SRAM}",
       os.path.join(os.path.join(ROOT, "chip/tb"), "tb_network.v")]
cmd += [os.path.join(os.path.join(ROOT, "chip/rtl"), f) for f in H.RTL_FILES]
b = subprocess.run(cmd, capture_output=True, text=True)
if b.returncode:
    print("COMPILE FAILED\n" + b.stderr[-1500:])
    sys.exit(1)
r = subprocess.run(["vvp", os.path.join(d, "net.vvp")], capture_output=True,
                   text=True, cwd=d)
out = r.stdout + r.stderr
if "RESULT COMPLETED" not in out:
    print("SIM DID NOT COMPLETE\n" + out[-800:])
    sys.exit(1)

if os.environ.get("SIMLOG"):
    print(out)

stats = {}
for line in open(os.path.join(d, "stats.txt")):
    k, v = line.split()
    stats[k] = int(v)
a = np.loadtxt(os.path.join(d, "a_dump.txt"), dtype=np.int64)
lo = np.loadtxt(os.path.join(d, "lo_dump.txt"), dtype=np.int64)

# the harness knows the memory layout: 8 images do not fit in one dump window
cmp = H.compare(a, lo, ref, n=NIMG)
d1, d2, d3 = cmp["conv1_max_delta"], cmp["conv2_max_delta"], cmp["logits_max_delta"]
acc = float((lo[:10 * NIMG].reshape(NIMG, 10).argmax(1) == y[idx]).mean())

print(f"BANKED={BANKED} DBUF={DBUF} BANKS={BANKS} imgs={NIMG}")
print(f"  cycles {stats['cycles']}  tiles {stats['tiles']}")
print(f"  deltas conv1 {d1} conv2 {d2} logits {d3}   accuracy {acc:.4f}")
print(f"  starve {stats['mem_starve']}  prime {stats['mem_prime']}  "
      f"defer {stats['mem_defer']}  fill {stats['mem_fill']}  "
      f"overlap {stats['mem_overlap']}")
print(f"  conflicts {stats['mem_conflicts']}  oob {stats['mem_oob']}  "
      f"occupancy {stats['buf_occupancy']}  requant {stats['requant_cycles']}")
ok = (d1 == 0 and d2 == 0 and d3 == 0)
print("  BIT EXACT" if ok else "  *** MISMATCH ***")
