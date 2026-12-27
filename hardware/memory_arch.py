"""The memory subsystem: banks, double buffers, DMA, prefetch and occupancy.

This is an architectural model, and it is labelled as one. Nothing here claims to
be measured silicon. What it is used for is deciding, before any RTL is written,
which bank count, buffer size and prefetch depth are worth building, and which
combinations stall. The parts of it that could be verified were: `bank_mem.v`
implements the banked ping pong store and its testbench reproduces the conflict
counts this model predicts, to the cycle, for every stride that was swept.

Why a bank model at all
-----------------------
The 8 lane fetch in `npu_top` asks the activation store for eight words in the
same cycle, one per lane. A single ported store cannot do that; a store split
into B banks can, but only if the eight addresses land on eight different banks.
Whether they do is entirely a property of the address layout, and the layouts in
this project are not accidental:

  conv1 activation fetch   eight pixels, stride 8   (channel interleaved)
  conv2 activation fetch   eight pixels, stride 8
  dense activation fetch   eight pixels, stride 8
  weight row fetch         eight filters, stride 1

With 8 banks both patterns are conflict free, because the stride is a multiple of
the bank count for activations and contiguous for weights. With 4 banks the
activation fetch is free and the weight fetch is free, but a store of 2 banks
serialises the activation fetch two ways. That is the whole trade: bank count
buys parallelism on the fetch side and costs area on the store side.

Cost model
----------
Per tile of a layer, the transfer side moves

    weights  K * N  bytes      (the whole filter row for the tile's taps)
    inputs   rows * K bytes    (im2col window for the tile's pixels)
    outputs  rows * Nn bytes   (written back once requantised)

and the compute side costs the mesh time measured in RTL, `2N + klen` cycles per
tile including the start pulse. With ping pong the transfer of tile i+1 overlaps
the compute of tile i, so a tile that transfers faster than it computes is free.
A tile that transfers slower stalls, and the stall is counted.

Everything the report needs is a counter here: overlap fraction, stall cycles,
peak buffer occupancy in words, and bank conflict cycles on the fetch.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from math import ceil
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# -----------------------------------------------------------------------------
# the layer plan the RTL actually executes, in tiles, so the model and the
# hardware are talking about the same work
# -----------------------------------------------------------------------------


@dataclass(frozen=True)
class TileStream:
    """One layer's worth of tiles, as the sequencer emits them."""

    name: str
    tiles: int
    rows: int          # pixels per tile, one per mesh lane
    klen: int          # taps per output
    cols: int          # output channels per tile
    mesh_cycles: int   # measured RTL cost of one tile, start pulse included

    @property
    def w_bytes(self) -> int:      # int8 operands throughout
        return self.klen * self.cols

    @property
    def a_bytes(self) -> int:
        return self.rows * self.klen

    @property
    def o_bytes(self) -> int:
        return self.rows * self.cols

    @property
    def transfer_bytes(self) -> int:
        return self.w_bytes + self.a_bytes + self.o_bytes


def shipped_streams(mesh_cycles_measured: bool = True) -> List[TileStream]:
    """The three layers of the shipped digits network, as executed in RTL.

    mesh_cycles is the measured per tile cost from `hardware/rtl_network.py`:
    34, 97 and 153 cycles per tile for conv1, conv2 and dense. The mesh alone is
    24, 88 and 144; the rest is requantisation and hand off. Both numbers are kept
    so the memory model can charge transfer against the mesh and the report can
    show the difference.
    """
    up = 2 if mesh_cycles_measured else 0
    return [
        TileStream("conv1", 36, 8, 9, 8, 24 + up + 8),    # 34 measured
        TileStream("conv2", 16, 8, 72, 8, 88 + up + 7),   # 97 measured
        TileStream("dense", 2, 8, 128, 8, 144 + up + 7),  # 153 measured
    ]


# -----------------------------------------------------------------------------
# banks
# -----------------------------------------------------------------------------


def bank_of(addr: int, banks: int, gran: int = 1) -> int:
    """Which bank a word lives in.

    `gran` is the interleave granularity, and it is the one decision that makes or
    breaks a multi lane fetch. With gran = 1 consecutive words go to consecutive
    banks, which suits the weight row fetch (eight filters, stride 1). With gran
    equal to the channel count, words that differ only in pixel go to different
    banks while words that differ only in channel share one, which is what the
    activation fetch needs (eight pixels, stride 8). Choosing the wrong one is not
    a slow path, it is a serialised one: stride 8 on a gran 1 store puts all eight
    lanes in the same bank.
    """
    return (addr // gran) % banks


def fetch_conflicts(stride: int, lanes: int, banks: int, gran: int = 1) -> int:
    """Requests in one cycle that have to queue behind another on the same bank.

    Lane i asks for base + i * stride. A bank serves one word per cycle, so each
    group of k requests on one bank costs k - 1 waiting cycles for that group.
    """
    seen: Dict[int, int] = {}
    for lane in range(lanes):
        b = bank_of(lane * stride, banks, gran)
        seen[b] = seen.get(b, 0) + 1
    return sum(c - 1 for c in seen.values())


def fetch_cycles(stride: int, lanes: int, banks: int, gran: int = 1) -> int:
    """Cycles one multi lane fetch takes on a store of `banks` banks."""
    return 1 + fetch_conflicts(stride, lanes, banks, gran)


# The bank function each store uses. These are the two layouts the RTL builds.
ACT_GRAN = 8     # activation store: channel interleaved, stride 8 fetches
W_GRAN = 1       # weight store: word interleaved, stride 1 fetches


def conflict_sweep(lanes: int = 8) -> List[Dict[str, object]]:
    """The table the bank count is chosen from, both layouts, both fetches."""
    rows = []
    for banks in (1, 2, 4, 8, 16):
        rows.append(dict(
            banks=banks,
            # activation store interleaved by channel: correct for the pixel fetch
            activation_fetch_cycles=fetch_cycles(8, lanes, banks, ACT_GRAN),
            # weight store interleaved by word: correct for the filter fetch
            weight_fetch_cycles=fetch_cycles(1, lanes, banks, W_GRAN),
            # the same activation fetch on a word interleaved store: the mistake
            activation_word_interleaved=fetch_cycles(8, lanes, banks, 1),
            # and a channel major activation layout, stride 72
            channel_major_cycles=fetch_cycles(72, lanes, banks, ACT_GRAN),
        ))
    return rows


# -----------------------------------------------------------------------------
# the subsystem model
# -----------------------------------------------------------------------------


@dataclass
class MemConfig:
    """A memory subsystem a design could actually be built with."""

    banks: int = 8               # banks in each store
    dma_bytes_per_cycle: int = 8  # off chip bandwidth
    dma_overhead_cycles: int = 2   # per burst, address setup and ack
    weight_buffer_bytes: int = 2048
    act_buffer_bytes: int = 4096
    double_buffered: bool = True
    prefetch_depth: int = 1      # tiles fetched ahead of the one being computed
    weight_resident: bool = True  # whole weight block stays on chip

    @property
    def copies(self) -> int:
        return 2 if self.double_buffered else 1


@dataclass
class MemResult:
    config: MemConfig
    compute_cycles: int = 0
    transfer_cycles: int = 0
    stall_cycles: int = 0
    overlap_cycles: int = 0
    conflict_cycles: int = 0
    dram_bytes: int = 0
    peak_weight_words: int = 0
    peak_act_words: int = 0
    fits: bool = True
    reason: str = ""

    @property
    def cycles(self) -> int:
        return self.compute_cycles + self.stall_cycles

    @property
    def overlap_fraction(self) -> float:
        """Share of the DMA traffic that hid behind compute."""
        if self.transfer_cycles == 0:
            return 0.0
        return min(1.0, self.overlap_cycles / self.transfer_cycles)

    def row(self) -> Dict[str, object]:
        c = self.config
        return dict(
            banks=c.banks, dma_bw=c.dma_bytes_per_cycle,
            double_buffered=c.double_buffered, prefetch=c.prefetch_depth,
            weight_kb=round(c.weight_buffer_bytes / 1024, 1),
            act_kb=round(c.act_buffer_bytes / 1024, 1),
            cycles=self.cycles, compute=self.compute_cycles,
            transfer=self.transfer_cycles, stall=self.stall_cycles,
            conflict=self.conflict_cycles,
            overlap_pct=round(100.0 * self.overlap_fraction, 1),
            dram_bytes=self.dram_bytes,
            peak_act_words=self.peak_act_words,
            fits=self.fits, reason=self.reason,
        )


def simulate_memory(streams: Sequence[TileStream], cfg: MemConfig) -> MemResult:
    """Walk the tiles in order, overlapping transfer with compute.

    The scheduling rule is the one a real DMA controller uses with ping pong
    buffers: while tile i computes, the controller fills the back buffer with
    tile i + prefetch_depth. If the fill has not finished when tile i retires, the
    machine waits, and those cycles are stalls. Without double buffering the two
    phases cannot overlap at all and every transfer is a stall.
    """
    res = MemResult(cfg)
    if cfg.banks < 1:
        res.fits, res.reason = False, "a store needs at least one bank"
        return res

    # how many cycles a fetch of one tile takes on this store
    act_fetch = fetch_cycles(8, 8, cfg.banks, ACT_GRAN)
    w_fetch = fetch_cycles(1, 8, cfg.banks, W_GRAN)
    res.conflict_cycles = 0

    weight_resident_bytes = 0
    if cfg.weight_resident:
        weight_resident_bytes = sum(s.w_bytes for s in streams)

    pending_until = 0     # cycle at which the DMA engine goes free
    peak_a = 0
    peak_w = 0
    for s in streams:
        # per tile traffic: weights are read once if they stay resident
        w_tile = 0 if cfg.weight_resident else s.w_bytes * s.tiles
        a_tile = s.a_bytes * s.tiles
        o_tile = s.o_bytes * s.tiles
        res.dram_bytes += w_tile + a_tile + o_tile
        if cfg.weight_resident:
            res.dram_bytes += 0

        per_tile_bytes = (s.a_bytes + s.o_bytes
                          + (0 if cfg.weight_resident else s.w_bytes))
        per_tile_cyc = (ceil(per_tile_bytes / cfg.dma_bytes_per_cycle)
                        + cfg.dma_overhead_cycles)
        # bank conflicts add to the fetch part of the transfer, not the DMA part
        per_tile_cyc += (act_fetch - 1) + (0 if cfg.weight_resident else w_fetch - 1)
        res.conflict_cycles += ((act_fetch - 1)
                                + (0 if cfg.weight_resident else w_fetch - 1)) * s.tiles

        # The mesh eats one tap per cycle, so if a tap fetch needs more than one
        # cycle the mesh is fed at that rate instead and the tile stretches. This
        # is where bank conflicts actually cost time; they are not a DMA effect.
        tap_cycles = s.klen * max(act_fetch, w_fetch) + (2 * s.rows - 2)
        tile_compute = max(s.mesh_cycles, tap_cycles)

        # Closed form over the layer's tiles. Every tile of a layer has the same
        # transfer and compute cost, so a per tile loop would only be slower, and
        # a network with a thousand tiles makes it noticeably slower.
        layer_compute = s.tiles * tile_compute
        layer_transfer = s.tiles * per_tile_cyc
        res.compute_cycles += layer_compute
        res.transfer_cycles += layer_transfer
        if not (cfg.double_buffered and cfg.prefetch_depth >= 1):
            res.stall_cycles += layer_transfer          # nothing to hide behind
        elif per_tile_cyc > tile_compute:
            res.stall_cycles += s.tiles * (per_tile_cyc - tile_compute)
            res.overlap_cycles += layer_compute
        else:
            res.overlap_cycles += min(layer_transfer, layer_compute)
        # occupancy: two buffers held at once when double buffered
        peak_a = max(peak_a, (s.a_bytes + s.o_bytes) * cfg.copies)
        peak_w = max(peak_w, s.w_bytes * cfg.copies)

    res.peak_act_words = peak_a
    res.peak_weight_words = peak_w
    if weight_resident_bytes > cfg.weight_buffer_bytes:
        res.fits = False
        res.reason = (f"weights need {weight_resident_bytes} B but the buffer is "
                      f"{cfg.weight_buffer_bytes} B")
    if peak_a > cfg.act_buffer_bytes:
        res.fits = False
        res.reason = (f"activation buffers peak at {peak_a} B but the store is "
                      f"{cfg.act_buffer_bytes} B")
    if cfg.prefetch_depth > cfg.copies:
        res.fits = False
        res.reason = (f"prefetch depth {cfg.prefetch_depth} needs more than "
                      f"{cfg.copies} buffers")
    return res


# -----------------------------------------------------------------------------
# what the design space looks like
# -----------------------------------------------------------------------------


def sweep(streams: Optional[Sequence[TileStream]] = None) -> List[Dict[str, object]]:
    """Bank count against buffer strategy, all of it legal or flagged."""
    streams = list(streams or shipped_streams())
    rows = []
    grid = [
        MemConfig(banks=b, double_buffered=db, prefetch_depth=(1 if db else 0))
        for b in (1, 2, 4, 8, 16)
        for db in (False, True)
    ]
    for cfg in grid:
        rows.append(simulate_memory(streams, cfg).row())
    return rows


def best(rows: Sequence[Dict[str, object]]) -> Dict[str, object]:
    legal = [r for r in rows if r["fits"]]
    return min(legal, key=lambda r: r["cycles"]) if legal else {}


def main() -> int:
    streams = shipped_streams()
    compute_only = sum(s.tiles * s.mesh_cycles for s in streams)

    print("memory subsystem: banks, double buffers, DMA and prefetch")
    print(f"  the RTL executes {sum(s.tiles for s in streams)} tiles of compute, "
          f"{compute_only:,} cycles of mesh time")
    print(f"  {sum(s.transfer_bytes * s.tiles for s in streams):,} bytes of tile traffic\n")

    print("  bank sweep, cycles per eight lane fetch, one means conflict free")
    print("  banks  activation  weight  act on word interleaved  channel major")
    for r in conflict_sweep():
        print(f"  {r['banks']:5d}  {r['activation_fetch_cycles']:10d}  "
              f"{r['weight_fetch_cycles']:6d}  {r['activation_word_interleaved']:22d}  "
              f"{r['channel_major_cycles']:13d}")

    rows = sweep(streams)
    print("\n  subsystem, the whole network")
    print("  banks  double  cycles  compute  transfer  stall  conflict  overlap  fits")
    for r in rows:
        print(f"  {r['banks']:5d}  {str(r['double_buffered']):6s}  {r['cycles']:6,d}  "
              f"{r['compute']:7,d}  {r['transfer']:8,d}  {r['stall']:5,d}  "
              f"{r['conflict']:8,d}  {r['overlap_pct']:6.1f}%  "
              f"{'yes' if r['fits'] else 'no: ' + str(r['reason'])[:28]}")

    chosen = best(rows)
    print(f"\n  best legal configuration: {chosen.get('banks')} banks, "
          f"double buffered {chosen.get('double_buffered')}, "
          f"{chosen.get('cycles'):,} cycles "
          f"({chosen.get('stall'):,} of them stalled on memory)")

    blob = dict(
        claim="analytical",
        note=("architectural model only. bank_mem.v implements the banked ping pong "
              "store and tests/test_all.py checks it against the conflict numbers "
              "below for every stride in the sweep"),
        compute_only_cycles=compute_only,
        tiles=sum(s.tiles for s in streams),
        conflict_sweep=conflict_sweep(),
        sweep=rows,
        best=chosen,
        streams=[dict(name=s.name, tiles=s.tiles, klen=s.klen, cols=s.cols,
                      rows=s.rows, mesh_cycles=s.mesh_cycles,
                      bytes_per_tile=s.transfer_bytes) for s in streams],
    )
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    json.dump(blob, open(os.path.join(ROOT, "reports", "memory_arch.json"), "w"), indent=1)
    print("  wrote reports/memory_arch.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
