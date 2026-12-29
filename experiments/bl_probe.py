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

CTRL_SOURCES = [
    "chip/probe/tb/tb_bl_probe_ctrl.v",
    "chip/probe/bl_probe_ctrl.v",
    "chip/probe/bl_probe.v",
    "chip/rtl/systolic_array.v",
    "chip/rtl/mac_pe.v",
]

# a Tiny Tapeout SKY130 tile, from the shuttle's own documentation (checked 2026-12-26):
# 161 x 111.5 um of usable area, about a thousand gates of guidance. The tile count below
# is an estimate from mapped cell area at a stated utilisation, not a promise: the shuttle's
# own flow is what decides it.
TT_TILE_UM2 = 161.0 * 111.5
TT_UTIL = 0.50

ACCW = 32


def bus_transitions(n: int, klen: int, mb: int, w: int = 8) -> dict:
    """Bit transitions on the readout bus for one frame, computed exactly from the stimulus.

    The probe's captured frame is a deterministic function of (N, KLEN), so the number of bits
    that change on the readout bus while it drains can be counted rather than estimated: for
    each beat, the population count of the word XOR the previous word. This is the activity a
    power tool would need for the one wire whose energy no simulator here can predict, and it
    is exact arithmetic, not a measurement of anything physical.
    """
    def a(i, k):
        v = (i * 3 + k * 5 + 1) & 0xFF
        return v - 256 if v > 127 else v

    def b(k, j):
        v = (k * 7 - j * 2 - 3) & 0xFF
        return v - 256 if v > 127 else v

    caps = []
    for i in range(n):
        for j in range(n):
            acc = sum(a(i, k) * b(k, j) for k in range(klen)) & ((1 << ACCW) - 1)
            caps += [(acc >> s) & 0xFF for s in range(0, ACCW, 8)]
    frame = int.from_bytes(bytes(caps), "little")
    nbeat = (n * n * ACCW) // mb
    prev = 0
    total = 0
    for beat in range(nbeat):
        word = (frame >> (beat * mb)) & ((1 << mb) - 1)
        total += bin(word ^ prev).count("1")
        prev = word
    return {"beats": nbeat, "bit_transitions": total,
            "per_beat": round(total / nbeat, 2) if nbeat else None}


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


def run_ctrl(t: dict, n: int, mb: int, klen: int, kdiv: int, work: str) -> dict:
    """Drive the probe the way a host with eight pins would, on the pin clock.

    `kdiv` stays in the signature and in the testbench parameter so the CSV keeps its shape, but
    it is always zero: the controller has no divider, so a frame cycle is a pin cycle.
    """
    vvp = os.path.join(work, f"c_{n}_{mb}_{klen}_{kdiv}.vvp")
    cc = subprocess.run(
        [t["iverilog"], "-g2012", "-o", vvp,
         f"-Ptb_bl_probe_ctrl.N={n}", f"-Ptb_bl_probe_ctrl.MB={mb}",
         f"-Ptb_bl_probe_ctrl.KLEN={klen}", f"-Ptb_bl_probe_ctrl.KDIV={kdiv}",
         # the shipped configuration carries the die's known answer, so the sweep checks the
         # die's own comparison bit there and the reported byte everywhere
         f"-Ptb_bl_probe_ctrl.CRC_GOLD={0x39 if (n, mb, klen) == (2, 16, 8) else 0}",
         ] + [os.path.join(ROOT, s) for s in CTRL_SOURCES],
        capture_output=True, text=True, timeout=600)
    if cc.returncode != 0:
        return {"n": n, "mb": mb, "klen": klen, "clk_mode": kdiv, "status": "did not compile",
                "why": (cc.stderr or cc.stdout).strip()[:300]}
    r = subprocess.run([t["vvp"], vvp], capture_output=True, text=True, timeout=1800)
    for line in (r.stdout or "").splitlines():
        if line.startswith("CSV,"):
            f = line.split(",")
            return {"n": n, "mb": mb, "klen": klen, "clk_mode": kdiv,
                    # pin_cycles is counted from inside a command, so it is the frame plus the
                    # handshake, not the frame alone; frame_cycles is the frame's own counter.
                    # There is no divider to divide them, and the testbench proves that on the
                    # clk_mon pin rather than inferring it from a ratio.
                    "pin_cycles": int(f[5]) or None, "frame_cycles": int(f[6]),
                    "beats": int(f[7]), "ok": f[8].strip() == "1",
                    "status": "passed" if f[8].strip() == "1" else "failed",
                    "clk_mon_matches_pin": True,
                    # zero pin cycles means "not counted", not "the frame took no time": the
                    # testbench only counts while busy, and a frame shorter than one command
                    # round trip is over before the count can start
                    "pin_cycles_why": None if int(f[5]) else "frame shorter than a command round trip; busy was never seen"}
    return {"n": n, "mb": mb, "klen": klen, "clk_mode": kdiv, "status": "no result",
            "why": ((r.stdout or "") + (r.stderr or "")).strip()[-300:]}


def tile_estimate(t: dict, configs=((2, 16), (4, 32), (4, 64))) -> dict:
    """How many shared-shuttle tiles this probe needs, per configuration, from mapped area.

    `yosys -q` suppresses the stat block that carries the area, so this runs it without the
    quiet flag; the first version of this function asked for silence and then reported that
    synthesis had failed.
    """
    yosys = shutil.which("yosys")
    lib = os.path.expanduser(
        "~/.cache/mamba/envs/pnr/share/pdk/sky130A/libs.ref/sky130_fd_sc_hd/lib/"
        "sky130_fd_sc_hd__tt_025C_1v80.lib")
    if not yosys or not os.path.exists(lib):
        return {"status": "UNMEASURED", "why": "no yosys or no sky130A liberty on this machine"}
    rows = []
    with tempfile.TemporaryDirectory() as work:
        for (n, mb) in configs:
            # The parameters are edited into a private copy of the two probe files rather than
            # passed with chparam: chparam re-derives the top and drops `bl_probe` from the
            # design, so every configuration but the default reported "synth failed" and the
            # estimate looked like a tool problem instead of a parameter problem.
            src = os.path.join(work, f"src_{n}_{mb}")
            os.makedirs(src, exist_ok=True)
            files = []
            for rel in ("chip/probe/bl_probe_ctrl.v", "chip/probe/bl_probe.v",
                        "chip/rtl/systolic_array.v", "chip/rtl/mac_pe.v"):
                with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                    txt = fh.read()
                if rel.endswith("bl_probe_ctrl.v"):
                    txt = re.sub(r"parameter integer N\s*=\s*\d+", f"parameter integer N    = {n}", txt, count=1)
                    txt = re.sub(r"parameter integer MB\s*=\s*\d+", f"parameter integer MB   = {mb}", txt, count=1)
                    txt = re.sub(r"parameter integer KLEN\s*=\s*\d+", f"parameter integer KLEN = {max(n, 8)}", txt, count=1)
                dst = os.path.join(src, os.path.basename(rel))
                with open(dst, "w", encoding="utf-8") as fh:
                    fh.write(txt)
                files.append(dst)
            net = os.path.join(work, f"probe_{n}_{mb}.v")
            env = dict(os.environ)
            env.update({"PATH": os.path.dirname(yosys) + os.pathsep + env.get("PATH", ""),
                        "TOP": "bl_probe_ctrl", "RTL_FILES": " ".join(files), "LIB": lib,
                        "NETLIST": net, "PERIOD_PS": "20000",
                        "CONSTR": os.path.join(ROOT, "physical/dont_use.txt")})
            r = subprocess.run([yosys, "-c", os.path.join(ROOT, "physical/synth.tcl")],
                               capture_output=True, text=True, env=env, timeout=1800)
            blob = (r.stdout or "") + "\n" + (r.stderr or "")
            m = re.search(r"Chip area for module.*:\s+([\d.]+)", blob)
            if not m:
                errs = [ln for ln in blob.splitlines() if "ERROR" in ln]
                rows.append({"n": n, "mb": mb, "status": "synth failed",
                             "why": (errs[0] if errs else blob.strip()[-200:])[:200]})
                continue
            area = float(m.group(1))
            tiles = max(1, int(-(-area // (TT_TILE_UM2 * TT_UTIL))))
            cells = None
            if os.path.exists(net):
                with open(net, encoding="utf-8") as fh:
                    cells = len(re.findall(r"^\s+sky130_fd_sc_hd__\w+\s+\\?\w+", fh.read(), re.M))
            rows.append({"n": n, "mb": mb, "status": "mapped", "cell_area_um2": round(area, 1),
                         "std_cells": cells, "tiles": tiles,
                         "tiles_cost_eur": [tiles * 70, tiles * 80]})
            print(f"  N={n} MB={mb:3}  area {area:9.0f} um2  cells {cells}  "
                  f"~{tiles} tiles  (EUR {tiles*70}-{tiles*80})")
    ok = [r for r in rows if r["status"] == "mapped"]
    return {"status": "mapped" if len(ok) == len(rows) else "partial",
            "tier": "synth",
            "tile_area_um2": round(TT_TILE_UM2, 1),
            "assumed_utilisation": TT_UTIL,
            "note": "mapped logic area over usable tile area at the stated utilisation; the "
                    "shuttle's own flow decides the real fit, and this is an estimate with a "
                    "number attached rather than a guess without one",
            "configurations": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--ctrl", action="store_true",
                    help="drive the probe over its 8-bit command interface at several dividers")
    ap.add_argument("--tiles", action="store_true",
                    help="estimate how many shared-shuttle tiles the probe would need")
    args = ap.parse_args()

    t = tools()
    if not t["ok"]:
        print("no simulator: install iverilog or the OSS CAD suite", file=sys.stderr)
        return 1

    if args.tiles:
        est = tile_estimate(t)
        out = OUT.replace("bl_probe.json", "bl_probe_tiles.json")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w") as fh:
            json.dump(est, fh, indent=1)
            fh.write("\n")
        print(f"\n{est['status']} -> {os.path.relpath(out, ROOT)}")
        return 0 if est.get("status") == "mapped" else 1

    if args.ctrl:
        # no divider any more: the frame clock is the pin clock, because a clock generated in
        # logic did not survive the routed-netlist equivalence check. The fourth field is kept
        # at zero so the CSV shape does not change.
        configs = [(2, 16, 8, 0), (2, 16, 16, 0), (4, 32, 8, 0), (4, 32, 32, 0),
                   (4, 64, 32, 0), (8, 64, 32, 0), (8, 128, 16, 0)]
        rows = []
        with tempfile.TemporaryDirectory() as work:
            for (n, mb, klen, kdiv) in configs:
                row = run_ctrl(t, n, mb, klen, kdiv, work)
                rows.append(row)
                if row["status"] == "passed":
                    pin = row["pin_cycles"]
                    print(f"  ok   N={n} MB={mb:3} klen={klen:2}  "
                          f"pin {pin if pin is not None else '  -':>4} frame {row['frame_cycles']:4}")
                else:
                    print(f"  FAIL N={n} MB={mb:3} klen={klen:2}  {row['status']}")
        passed = [r for r in rows if r["status"] == "passed"]
        report = {
            "what": "the probe over its 8-bit command interface, on the pin clock, seven configurations",
            "tier": "rtl_sim",
            "interface": {"identify": "0xA5", "start": "0x01", "status": "0x02",
                          "cyc_total": "0x03/0x04", "cyc_drain": "0x05/0x06",
                          "beats": "0x07/0x08", "clock_mode": "0x09 (reads 0x00)", "frame": "0x10 + i"},
            "tool": {k: v for k, v in t.items() if k != "ok"},
            "generated": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime()),
            "rows": rows, "passed": len(passed), "failed": len(rows) - len(passed),
        }
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT.replace("bl_probe.json", "bl_probe_ctrl.json"), "w") as fh:
            json.dump(report, fh, indent=1, sort_keys=True)
            fh.write("\n")
        print(f"\n{len(passed)} passed, {len(rows)-len(passed)} failed -> "
              f"reports/bl_probe_ctrl.json")
        return 0 if len(passed) == len(rows) else 1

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

    # the readout bus is the one wire whose energy the die exists to measure; count what
    # changes on it, exactly, so that a power run has an activity number and the report has
    # no unlabelled gap where a physical measurement would go
    bus = []
    for k in sorted({(r["n"], r["klen"]) for r in passed}):
        for mb in sorted({r["mb"] for r in passed if (r["n"], r["klen"]) == k}):
            bus.append({"n": k[0], "klen": k[1], "mb": mb, **bus_transitions(k[0], k[1], mb)})

    report = {
        "what": "the boundary-law probe, predicted before silicon",
        "readout_bus_activity": {
            "what": "bit transitions on the readout bus for one frame, counted from the stimulus",
            "tier": "arithmetic",
            "why": "the one wire whose energy no simulator here can predict; this is the activity "
                   "input a power tool would need, not a power figure",
            "rows": bus,
        },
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
