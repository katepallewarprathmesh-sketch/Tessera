"""The boundary-law probe: run the frame matrix in simulation, and write down what
silicon is supposed to say before any silicon exists.

The probe (chip/probe/bl_probe.v) streams a closed-form frame through the
unmodified systolic array, captures C when the wavefront retires, and drains it
over an MB-bit bus. Everything here is simulation, so every number in
reports/bl_probe.json is a prediction, and the file says so. That is the point:
a die is only worth buying if it can contradict a number committed before it was
ordered.

Two kinds of number come out of this sweep.

  counted   cycles to feed, to retire, and to read out, per (N, KLEN, MB). These
            are exact: the same RTL that would be taped out produced them.
  derived   MACs per cycle, the readout's share of the frame, and the operand
            port's rate, from the law in reports/genesis/generation10.json:
            a tile is only worth building if it is 2*N^3 MACs, because that is
            the port's break-even against the operand stream.

What the sweep is looking for is the knee: the bus width past which adding wire
buys nothing. In simulation the readout is one beat a cycle whatever MB is, so
the model says the frame gets shorter forever. On silicon the bus has
capacitance, and the knee is where the two stop agreeing. That gap is the only
thing a tapeout of this design can discover, and it is why the probe exists.

    python3 experiments/bl_probe.py                the whole matrix
    python3 experiments/bl_probe.py --quick        three configurations
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports", "bl_probe.json")

SOURCES = [
    "chip/probe/tb/tb_bl_probe.v",
    "chip/probe/bl_probe.v",
    "chip/rtl/systolic_array.v",
    "chip/rtl/mac_pe.v",
]

ACCW = 32


def tools() -> dict:
    """iverilog, from PATH or from the OSS CAD suite the rest of the repo uses."""
    iv = shutil.which("iverilog")
    vv = shutil.which("vvp")
    if not iv or not vv:
        suite = os.path.expanduser("~/.cache/eda/oss-cad-suite/bin")
        if os.path.isdir(suite):
            iv = iv or os.path.join(suite, "iverilog")
            vv = vv or os.path.join(suite, "vvp")
    return {"iverilog": iv, "vvp": vv, "ok": bool(iv and vv)}


def run_one(t: dict, n: int, mb: int, klen: int, work: str) -> dict:
    """Compile the probe at one configuration and run it. Returns its CSV row."""
    vvp = os.path.join(work, f"p_{n}_{mb}_{klen}.vvp")
    cc = subprocess.run(
        [t["iverilog"], "-g2012", "-o", vvp,
         f"-Ptb_bl_probe.N={n}", f"-Ptb_bl_probe.MB={mb}", f"-Ptb_bl_probe.KLEN={klen}",
         ] + [os.path.join(ROOT, s) for s in SOURCES],
        capture_output=True, text=True, timeout=300)
    if cc.returncode != 0:
        return {"n": n, "mb": mb, "klen": klen, "status": "did not compile",
                "why": (cc.stderr or cc.stdout).strip()[:400]}
    r = subprocess.run([t["vvp"], vvp], capture_output=True, text=True, timeout=600)
    row = None
    for line in (r.stdout or "").splitlines():
        if line.startswith("CSV,"):
            f = line.split(",")
            row = {"cyc_total": int(f[4]), "cyc_drain": int(f[5]),
                   "beats": int(f[6]), "macs": int(f[7]), "ok": f[8] == "1"}
            break
    if row is None:
        return {"n": n, "mb": mb, "klen": klen, "status": "no result",
                "why": (r.stdout or r.stderr or "").strip()[-400:]}
    aw = n * n * ACCW
    row.update({"n": n, "mb": mb, "klen": klen, "status": "passed" if row["ok"] else "failed",
                "aw_bits": aw, "beats_expected": aw // mb,
                "lat_predicted": 2 * n + klen - 2,
                "cyc_predicted": 2 * n + klen - 2 + aw // mb,
                "macs_per_cycle": round(row["macs"] / row["cyc_total"], 3),
                "readout_share": round(row["beats"] / row["cyc_total"], 4),
                "macs_min_boundary": 2 * n**3,
                "meets_boundary": row["macs"] >= 2 * n**3})
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()

    t = tools()
    if not t["ok"]:
        print("no simulator: install iverilog or the OSS CAD suite", file=sys.stderr)
        return 1

    if args.quick:
        configs = [(4, 32, 8), (8, 64, 16), (2, 16, 4)]
    else:
        configs = []
        for n in (2, 4, 8):
            for klen in (n, 2 * n, 4 * n):
                for mb in (8, 16, 32, 64, 128, 256):
                    aw = n * n * ACCW
                    if aw % mb == 0 and mb <= aw:
                        configs.append((n, mb, klen))

    rows = []
    with tempfile.TemporaryDirectory() as work:
        for (n, mb, klen) in configs:
            row = run_one(t, n, mb, klen, work)
            rows.append(row)
            if row["status"] == "passed":
                print(f"  ok   N={n} MB={mb:3} klen={klen:2}  cycles {row['cyc_total']:4}"
                      f"  macs/cyc {row['macs_per_cycle']:6}  readout {row['readout_share']*100:5.1f}%")
            else:
                print(f"  FAIL N={n} MB={mb:3} klen={klen:2}  {row['status']}: {row.get('why','')}")

    passed = [r for r in rows if r["status"] == "passed"]
    failed = [r for r in rows if r["status"] != "passed"]

    # the knee, in simulation: the widest bus still buys cycles until the readout is
    # one beat, so this is a model result and the report labels it as one
    # The knee is per frame length, not per N: two rows with different klen are not
    # the same experiment, and averaging them was the first version of this block.
    knee = {}
    for n in sorted({r["n"] for r in passed}):
        for klen in sorted({r["klen"] for r in passed if r["n"] == n}):
            at = sorted([r for r in passed if r["n"] == n and r["klen"] == klen],
                        key=lambda r: r["mb"])
            if not at:
                continue
            knee[f"N{n}_klen{klen}"] = {
                "narrowest_bus": {"mb": at[0]["mb"], "cyc": at[0]["cyc_total"]},
                "widest_bus": {"mb": at[-1]["mb"], "cyc": at[-1]["cyc_total"]},
                "gain_from_narrowest_to_widest": round(at[0]["cyc_total"] / at[-1]["cyc_total"], 2),
                "macs_per_cycle_narrowest": at[0]["macs_per_cycle"],
                "macs_per_cycle_widest": at[-1]["macs_per_cycle"],
            }

    report = {
        "what": "the boundary-law probe, predicted before silicon",
        "tier": "rtl_sim",
        "rule": "every number here is a prediction. Nothing in this file was measured on a die, "
                "and the report is worthless if silicon agrees with it by accident: the "
                "pre-registered columns are cyc_drain, cyc_total and macs_per_cycle per row.",
        "tool": {k: v for k, v in t.items() if k != "ok"},
        "generated": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime()),
        "matrix": rows,
        "passed": len(passed),
        "failed": len(failed),
        "knee_model": knee,
        "law": {
            "source": "reports/genesis/generation10.json",
            "statement": "a tile is worth building at 2*N^3 MACs (stream_burst) or 4*N^3 "
                         "(stream_wide), because below that the operand port cannot be "
                         "amortised; per tile MACs = N^2 * klen",
            "checks": [
                {"n": r["n"], "klen": r["klen"], "macs": r["macs"],
                 "bound": r["macs_min_boundary"], "meets": r["meets_boundary"]}
                for r in passed if r["mb"] == min(x["mb"] for x in passed if x["n"] == r["n"])],
        },
        "what_silicon_adds": [
            "power at each MB: the readout's capacitance is the only cost simulation cannot see",
            "the knee's location, if it is not the widest bus in the sweep",
            "the maximum clock with real wires, against the 101.9 MHz mac_pe routed figure",
        ],
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"\n{len(passed)} passed, {len(failed)} failed -> {os.path.relpath(OUT, ROOT)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
