"""Where operands and partial sums live, and what a schedule costs to move.

The array cannot see off chip memory without paying for it, so every byte in the
cost model is charged at the level it is read from. A resident weight block is
read once from off chip and then served from the local buffer; a streamed block
is paid for at every tile that needs it. This distinction is the whole of the
predictive data reuse lever, so it is tracked rather than estimated.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class MemorySpec:
    """The memory a design has, not the memory it would like."""

    local_bytes: int = 32 * 1024      # scratchpad next to the array
    dram_bw_bytes: int = 16           # bytes per cycle off chip
    precision: str = "int8"


@dataclass
class Traffic:
    weights_local: int = 0
    weights_dram: int = 0
    acts_local: int = 0
    acts_dram: int = 0
    spill_local: int = 0
    peak_buffer: int = 0

    @property
    def dram_bytes(self) -> int:
        return self.weights_dram + self.acts_dram

    @property
    def local_bytes(self) -> int:
        return self.weights_local + self.acts_local + self.spill_local

    @property
    def total_bytes(self) -> int:
        return self.dram_bytes + self.local_bytes

    def add(self, other: "Traffic") -> "Traffic":
        return Traffic(
            self.weights_local + other.weights_local,
            self.weights_dram + other.weights_dram,
            self.acts_local + other.acts_local,
            self.acts_dram + other.acts_dram,
            self.spill_local + other.spill_local,
            max(self.peak_buffer, other.peak_buffer),
        )


def buffer_peak_bytes(tm: int, tn: int, tk: int, precision: str, copies: int = 2) -> int:
    """Bytes the tile needs live at once: A block, B block and the accumulators.

    `copies` is 2 by default because a double buffered schedule holds the next
    tile's operands while the current one drains, which is what packed ramps
    cost. The buffer check is against this number, not against the total.
    """
    from .energy_model import acc_bytes, width_bytes

    w = width_bytes(precision)
    return copies * (tm * tk + tk * tn) * w + tm * tn * acc_bytes(precision)


def fits(peak_bytes: int, spec: MemorySpec) -> bool:
    return peak_bytes <= spec.local_bytes
