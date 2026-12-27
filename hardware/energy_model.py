"""Energy per operation and per byte, as a model rather than a measurement.

Nothing here is silicon data. These are the classic 45 nm switching numbers,
scaled by bit width, and they are used only to rank configurations against each
other. The report labels every energy figure it prints as modelled, and no
result from this file may be presented as measured power. When the flow gains
per-node liberty files for the new mappings, this module is the single place
that has to change.

Reference points the constants follow: an 8 by 8 bit multiply in 45 nm costs
about 0.2 pJ, a 32 bit accumulate about 0.1 pJ, a 32 kbit local buffer read
about 5 pJ, and a wide off chip read about 640 pJ (Horowitz, ISSCC 2014).
"""

from __future__ import annotations

from dataclasses import dataclass

# energy in picojoules for one operation or one byte at the stated width
PRECISIONS = {
    "int4": dict(bits=4, mac_pj=0.11, byte_local_pj=0.020, byte_dram_pj=0.90, acc_bits=32),
    "int8": dict(bits=8, mac_pj=0.20, byte_local_pj=0.035, byte_dram_pj=1.30, acc_bits=32),
    "fp16": dict(bits=16, mac_pj=0.90, byte_local_pj=0.070, byte_dram_pj=1.60, acc_bits=32),
    "bf16": dict(bits=16, mac_pj=0.80, byte_local_pj=0.070, byte_dram_pj=1.60, acc_bits=32),
}

# where a byte comes from decides what it costs
LEVELS = ("local", "dram")


@dataclass
class EnergyBreakdown:
    mac_pj: float
    operand_pj: float
    spill_pj: float

    @property
    def total_pj(self) -> float:
        return self.mac_pj + self.operand_pj + self.spill_pj


def mac_energy(macs: int, precision: str) -> float:
    if precision not in PRECISIONS:
        raise ValueError(f"unknown precision {precision}")
    return macs * PRECISIONS[precision]["mac_pj"]


def byte_energy(nbytes: int, level: str, precision: str) -> float:
    if level not in LEVELS:
        raise ValueError(f"unknown memory level {level}")
    key = "byte_local_pj" if level == "local" else "byte_dram_pj"
    return nbytes * PRECISIONS[precision][key]


def breakdown(macs: int, local_bytes: int, dram_bytes: int, spill_bytes: int,
              precision: str) -> EnergyBreakdown:
    return EnergyBreakdown(
        mac_pj=mac_energy(macs, precision),
        operand_pj=byte_energy(local_bytes, "local", precision)
        + byte_energy(dram_bytes, "dram", precision),
        spill_pj=byte_energy(spill_bytes, "local", precision),
    )


def acc_bytes(precision: str) -> int:
    return PRECISIONS[precision]["acc_bits"] // 8


def width_bytes(precision: str) -> int:
    return PRECISIONS[precision]["bits"] // 8
