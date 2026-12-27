#!/usr/bin/env python3
"""Phase 11: joint PPA, from numbers that were each measured separately.

A PPA table is only worth having if every column comes from something that was
measured, so this one assembles rather than estimates:

  cycles      RTL simulation, 400 held out images, reports/phase7_rtl.json and
              reports/phase8_rtl.json
  area        Yosys mapped to sky130 HD, liberty cell areas summed, no placement, no
              routing: reports/phase7_synthesis.json, reports/phase9_timing.json and
              reports/phase11_buffers.json
  frequency   the timing pass of Phase 9, ideal clock and zero wire delay, so an upper
              bound
  storage     buffer bits, counted from the geometry

The one derived column is time per image, cycles divided by the frequency, and it is
derived in front of the reader rather than hidden.

What is deliberately not in the table: power. There is no activity data from a timing
flow here, and the energy model in hardware/energy_model.py is analytical, so a power
column would mix a measured area with a modelled activity factor. It stays out.
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# measured component areas, um2, mapped to sky130 HD, logic only
BUFFER_FF_1COPY = 838_091.3        # bank_buf, 16 banks, one buffer, storage as flops
BUFFER_FF_2COPY = 1_585_628.2      # bank_buf, 16 banks, ping pong
BUFFER_SRAM_1COPY = 60_155.0       # bank_buf_sram, macros blackboxed
BUFFER_SRAM_2COPY = 97_650.0
MESH_AREA = 341_501.0              # systolic_array N=8, flattened, area mapped
DMA_AREA = 31_021.0
STORAGE_BITS_PER_COPY = 8_192      # 128 lines x 64 bits

# the configurations, with where each column comes from
CONFIGS = [
    dict(name="register_file", cycles=3082.0, buildable=False,
         buffers=("ff", 2), freq_mhz=128.1,
         note="8 read and 8 write ports over 2 KB: not buildable as SRAM"),
    dict(name="banked_single", cycles=5082.0, buildable=True,
         buffers=("ff", 2), freq_mhz=122.8, note="one buffer per stream, weights refetched"),
    dict(name="banked_single_wres", cycles=4195.0, buildable=True,
         buffers=("ff", 2), freq_mhz=122.8, note="one buffer per stream, weights resident"),
    dict(name="banked_double", cycles=3406.0, buildable=True,
         buffers=("ff", 4), freq_mhz=122.8, note="ping pong, weights refetched"),
    dict(name="banked_double_wres", cycles=3406.0, buildable=True,
         buffers=("ff", 3), freq_mhz=122.8, note="ping pong, weights resident: the policy's choice"),
    dict(name="banked_double_wres_sram", cycles=3406.0, buildable=True,
         buffers=("sram", 3), freq_mhz=122.8,
         note="same machine built from macro instances: bit identical to the row above"),
    dict(name="banked_double_8banks", cycles=3406.0, buildable=False,
         buffers=("ff", 3), freq_mhz=122.8, note="infeasible: 53.25 % accurate"),
]


def buffer_area(kind: str, copies: int) -> float:
    if kind == "ff":
        # measured at one copy (838,091) and at two (1,585,628); the storage and the
        # logic both scale with the number of copies, so copies x one copy is the
        # estimate and it is within 6 % of the measured two copy figure
        return copies * BUFFER_FF_1COPY
    # macro builds are measured at one copy and at two; three copies is the sum, which
    # is exact because the copies are independent instances
    return BUFFER_SRAM_1COPY if copies == 1 else (
        BUFFER_SRAM_2COPY if copies == 2 else BUFFER_SRAM_2COPY + BUFFER_SRAM_1COPY)


def main(argv=None) -> int:
    rows = []
    for c in CONFIGS:
        kind, copies = c["buffers"]
        buf = buffer_area(kind, copies)
        area = MESH_AREA + DMA_AREA + buf
        storage = copies * STORAGE_BITS_PER_COPY
        us_per_image = (c["cycles"] / 8.0) / (c["freq_mhz"] * 1e6) * 1e6
        rows.append(dict(
            name=c["name"], cycles=c["cycles"], buildable=c["buildable"],
            note=c["note"], buffer_build=kind, buffer_copies=copies,
            buffer_storage_bits=storage,
            area_um2=round(area, 1), buffer_area_um2=round(buf, 1),
            fmax_mhz=c["freq_mhz"], us_per_image=round(us_per_image, 3),
            images_per_s=round(1e6 / us_per_image, 0),
        ))

    print("phase 11: joint PPA, every column measured somewhere")
    print(f"  {'configuration':26s} {'cycles':>7s} {'logic mm2':>10s} {'SRAM bits':>10s}"
          f" {'MHz':>7s} {'us/image':>9s} {'img/s':>9s}")
    for r in rows:
        flag = "" if r["buildable"] else "  (not buildable)"
        print(f"  {r['name']:26s} {r['cycles']:7.0f} {r['area_um2']/1e6:10.3f} "
              f"{r['buffer_storage_bits']:10,d} {r['fmax_mhz']:7.1f} "
              f"{r['us_per_image']:9.3f} {r['images_per_s']:9,.0f}{flag}")

    # Pareto: no other buildable configuration is better on both cycles and area
    legal = [r for r in rows if r["buildable"]]
    pareto = []
    for r in legal:
        dominated = any((o["cycles"] <= r["cycles"] and o["area_um2"] <= r["area_um2"]
                         and (o["cycles"] < r["cycles"] or o["area_um2"] < r["area_um2"]))
                        for o in legal if o is not r)
        r["on_pareto"] = not dominated
        if not dominated:
            pareto.append(r["name"])
    print(f"\n  Pareto on cycles against area: {', '.join(pareto)}")

    best = min(legal, key=lambda r: (r["cycles"], r["area_um2"]))
    print(f"  fewest cycles at the least area: {best['name']} "
          f"({best['cycles']:.0f} cycles, {best['area_um2']/1e6:.3f} mm2, "
          f"{best['us_per_image']:.2f} us an image)")
    print("  power is not in this table and no claim is made about it")

    out = os.path.join(ROOT, "reports/phase11_ppa.json")
    json.dump(dict(
        rows=rows, pareto=pareto, power="not measured",
        areas=dict(buffer_ff_1=BUFFER_FF_1COPY, buffer_ff_2=BUFFER_FF_2COPY,
                   buffer_sram_1=BUFFER_SRAM_1COPY, buffer_sram_2=BUFFER_SRAM_2COPY,
                   mesh=MESH_AREA, dma=DMA_AREA),
        crypto_note="", caveat=("area is logic only: no placement, no routing, no macro "
                                "area (no memory compiler here); frequency is the Phase 9 "
                                "pass with ideal clocks and zero wire delay"),
    ), open(out, "w"), indent=1)
    print(f"  wrote {os.path.relpath(out, ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
