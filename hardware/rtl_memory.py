"""Run the banked store in RTL and check it against the memory model.

The point of this file is the last line of it: the conflict counts the
architectural model predicts and the conflict counts the hardware produces have
to be the same numbers. A bank model that was never implemented is a claim; this
turns it into a comparison, and `tests/test_all.py` fails if they ever drift.

  analytical   hardware/memory_arch.py   predicted conflicts, cycles, occupancy
  RTL simulated chip/tb/tb_bank_mem.v    actual conflicts, data integrity

Nothing here is a synthesis or timing result.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RTL = os.path.join(ROOT, "chip", "rtl")
TB = os.path.join(ROOT, "chip", "tb")
TOOL = os.environ.get("EDA_BIN", "/home/user/.cache/eda/oss-cad-suite/bin")

sys.path.insert(0, ROOT)

from hardware.memory_arch import (  # noqa: E402
    ACT_GRAN, W_GRAN, MemConfig, fetch_conflicts, shipped_streams, simulate_memory,
)

LANES = 8
BANKS = 8
FETCHES = 4


def run_tb(workdir: str) -> Dict[str, object]:
    iverilog = os.path.join(TOOL, "iverilog")
    vvp = os.path.join(TOOL, "vvp")
    if not (os.path.exists(iverilog) and os.path.exists(vvp)):
        return dict(ok=False, reason="iverilog not installed")
    src = [os.path.join(RTL, "bank_mem.v"), os.path.join(TB, "tb_bank_mem.v")]
    c = subprocess.run([iverilog, "-g2012", "-o", os.path.join(workdir, "bm.vvp")] + src,
                       capture_output=True, text=True, cwd=workdir)
    if c.returncode != 0:
        return dict(ok=False, reason="compile failed", log=c.stderr[-800:])
    r = subprocess.run([vvp, os.path.join(workdir, "bm.vvp")],
                       capture_output=True, text=True, cwd=workdir)
    out = r.stdout
    if "BANK_MEM DONE" not in out:
        return dict(ok=False, reason="simulation did not finish", log=out[-800:])
    got = {}
    for m in re.finditer(r"^(GRAN \d+ (?:stride \d+ conflicts|mismatches)) (\d+)$",
                         out, re.M):
        got[m.group(1)] = int(m.group(2))
    return dict(ok=True, counts=got, log=out)


def main() -> int:
    workdir = tempfile.mkdtemp(prefix="tessera_bank_")
    try:
        res = run_tb(workdir)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    print("banked store: model against RTL")
    if not res["ok"]:
        print(f"  the RTL run failed: {res['reason']}")
        print(res.get("log", "")[-600:])
        return 1

    counts = res["counts"]
    checks: List[Dict[str, object]] = []

    # per fetch conflict counts the model predicts, times the number of fetches
    for label, gran, stride, key in (
        ("activation layout, stride 8", ACT_GRAN, 8, "GRAN 8 stride 8 conflicts"),
        ("activation layout, stride 1", ACT_GRAN, 1, "GRAN 8 stride 1 conflicts"),
        ("weight layout, stride 1", W_GRAN, 1, "GRAN 1 stride 1 conflicts"),
        ("weight layout, stride 8", W_GRAN, 8, "GRAN 1 stride 8 conflicts"),
    ):
        model = fetch_conflicts(stride, LANES, BANKS, gran)
        rtl = counts.get(key, -1)
        want = model * FETCHES
        checks.append(dict(check=label, model_per_fetch=model, model_total=want,
                           rtl_total=rtl, agree=rtl == want))
    for key in ("GRAN 8 mismatches", "GRAN 1 mismatches"):
        checks.append(dict(check=key, model_per_fetch=None, model_total=0,
                           rtl_total=counts.get(key, -1),
                           agree=counts.get(key, -1) == 0))

    print("  layout                          model  RTL  agree")
    for c in checks:
        per = "-" if c["model_per_fetch"] is None else str(c["model_per_fetch"])
        print(f"  {c['check']:30s} {per:>6s} {c['rtl_total']:>4d}  "
              f"{'yes' if c['agree'] else 'NO'}")

    # the subsystem model, for the record, alongside the numbers above
    streams = shipped_streams()
    best_cfg = MemConfig(banks=8, double_buffered=True, prefetch_depth=1)
    worst_cfg = MemConfig(banks=1, double_buffered=False, prefetch_depth=0)
    best = simulate_memory(streams, best_cfg)
    worst = simulate_memory(streams, worst_cfg)
    print(f"\n  subsystem model: {best.cycles:,} cycles with 8 banks double buffered "
          f"({best.stall_cycles:,} stalled), {worst.cycles:,} with one bank single "
          f"buffered ({worst.stall_cycles:,} stalled)")

    all_agree = all(c["agree"] for c in checks)
    blob = dict(
        claim="rtl", tool="Icarus Verilog",
        note="banked ping pong store, conflict counts compared against the model",
        lanes=LANES, banks=BANKS, fetches=FETCHES,
        checks=checks, all_agree=bool(all_agree),
        subsystem_model=dict(
            best=best.row(), worst=worst.row(),
        ),
    )
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    json.dump(blob, open(os.path.join(ROOT, "reports", "rtl_memory.json"), "w"), indent=1)
    print(f"  wrote reports/rtl_memory.json")
    print(f"  {'MODEL AND RTL AGREE' if all_agree else 'MODEL AND RTL DISAGREE'}")
    return 0 if all_agree else 1


if __name__ == "__main__":
    raise SystemExit(main())
