"""The activation store as a memory a foundry would make, priced on real accesses.

The store in the datapath today is a register file: eight read ports and eight write ports of
flops, 4 KB, and nothing a memory compiler would build. Every access pattern it actually sees has
been recorded from a simulation of the whole network (`chip/tb/tb_network.v`, plusarg ACTTRACE),
and this module replays that trace through a banked single-port store to answer one question:

    what does a realisable activation store cost, in cycles and in storage?

The banked store:

    16 banks, each 64 bits wide and 32 lines deep, one access per bank per cycle
    a line is eight int8 activations, the eight lanes of one tile
    wide read   : one line per cycle, the DMA filling a stream buffer
    wide write  : one line per cycle, the requantiser committing eight outputs
    host load   : one word per cycle, read modify write, preload only

Two consequences are unavoidable and are counted rather than assumed. A read and a write can land
in the same bank in the same cycle, and a bank can only do one thing. The design gives the read
priority, because the DMA must not stall, and hangs the write in a small queue that commits when
its bank is free. The trace says how deep that queue ever has to be, which is the number that
decides whether the design is realisable or merely described.

Run it on a fresh trace:

    python3 hardware/act_trace_dump.py            # captures one batch, writes reports/act_trace.txt
    python3 hardware/act_store.py                 # the analysis, reads the committed .gz

Or point it at a trace you already have:

    python3 hardware/act_store.py --trace path/to/act_trace.txt
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_TRACE = os.path.join(ROOT, "reports", "act_trace.txt.gz")

LANES = 8
BANKS = 16
LINE = 8                 # words per line: one per lane
DEPTH_WORDS = 4096
LINES_TOTAL = DEPTH_WORDS // LINE           # 512 lines
LINES_PER_BANK = LINES_TOTAL // BANKS       # 32


@dataclass
class Access:
    cycle: int
    d_addr: int
    fill: bool
    h_load: bool
    h_addr: int
    h_data: int
    we: List[int] = field(default_factory=list)
    w_addr: List[int] = field(default_factory=list)
    w_data: List[int] = field(default_factory=list)
    memory_fill: int = 0


def open_trace(path: str):
    """Traces are committed gzipped: half a megabyte of text is 32 KB on disk."""
    if path.endswith(".gz"):
        import gzip
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, encoding="utf-8", errors="replace")


def read_trace(path: str) -> List[Access]:
    out: List[Access] = []
    with open_trace(path) as fh:
        for line in fh:
            f = line.split()
            if len(f) < 6 + 3 * LANES:
                continue
            vals = []
            for v in f[:6 + 3 * LANES]:      # x and z are "not an access", not an error
                try:
                    vals.append(int(v))
                except ValueError:
                    vals.append(int(v.replace("x", "0").replace("z", "0"), 2)
                                if set(v) <= set("01xz") else 0)
            fill_now = vals[5] > (out[-1].memory_fill if out else vals[5])
            out.append(Access(cycle=vals[0], d_addr=vals[1], fill=fill_now,
                              memory_fill=vals[5],
                              h_load=bool(vals[2]), h_addr=vals[3], h_data=vals[4],
                              we=[vals[6 + 3 * i] for i in range(LANES)],
                              w_addr=[vals[7 + 3 * i] for i in range(LANES)],
                              w_data=[vals[8 + 3 * i] for i in range(LANES)]))
    return out


def bank_of(word_addr: int) -> int:
    return (word_addr // LINE) % BANKS


def line_of(word_addr: int) -> int:
    return word_addr // LINE


def word_in_line(word_addr: int) -> int:
    return word_addr % LINE


@dataclass
class Report:
    cycles: int
    read_cycles: int
    write_cycles: int
    host_cycles: int
    aligned_writes: int
    split_writes: int
    read_write_same_bank: int
    read_write_same_line: int
    write_blocked_by_read: int
    read_hits_pending_line: int
    max_queue_depth: int
    queue_overflow: int
    queue_histogram: dict
    write_line_bytes: int
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in
                ("cycles", "read_cycles", "write_cycles", "host_cycles", "aligned_writes",
                 "split_writes", "read_write_same_bank", "read_write_same_line",
                 "write_blocked_by_read",
                 "read_hits_pending_line", "max_queue_depth", "queue_overflow",
                 "queue_histogram", "write_line_bytes")}


def analyse(trace: Sequence[Access], banks: int = BANKS, line_words: int = LINE,
            queue_depth: int = 8) -> Report:
    """Replay the trace through the banked store and count what it costs.

    Priority: the read gets its bank every cycle. A write commits when its bank is not the bank
    being read this cycle, otherwise it waits in the queue. A read whose line is still queued is
    forwarded from the queue, which is why the store stays coherent without stalling the DMA.
    """
    pending: List[int] = []          # lines waiting to be committed, oldest first
    hist = {i: 0 for i in range(queue_depth + 1)}
    r_cycles = w_cycles = h_cycles = 0
    aligned = split = same_bank = same_line = forwarded = blocked = 0
    overflow = 0

    for a in trace:
        read_line: Optional[int] = None
        if a.fill:
            r_cycles += 1
            read_line = line_of(a.d_addr)
            read_bank = read_line % banks
            if read_line in pending:                     # not yet committed: forward it
                forwarded += 1
            # a write to the same bank cannot happen this cycle
            if pending and (pending[0] % banks) == read_bank:
                same_bank += 1
        else:
            read_bank = -1

        # writes: eight consecutive words starting at lane 0's address
        if any(a.we):
            lane0 = a.w_addr[0]
            lo, hi = lane0, max(a.w_addr[i] for i in range(LANES) if a.we[i])
            first, last = line_of(lo), line_of(hi)
            if first == last:
                aligned += 1
                targets = [first]
            else:
                split += 1
                targets = [first, last]
            # a direct collision: this write line wants the bank the read is using
            if read_line is not None:
                if any((t % banks) == (read_line % banks) for t in targets):
                    blocked += 1
                    if first == read_line or last == read_line:
                        same_line += 1
            for t in targets:
                if t not in pending:
                    if len(pending) >= queue_depth:
                        overflow += 1
                        continue
                    pending.append(t)
                    hist[len(pending)] = hist.get(len(pending), 0) + 1
            w_cycles += 1

        if a.h_load:
            h_cycles += 1

        # commit at most one queued line per cycle, and never into the bank being read
        if pending and (pending[0] % banks) != read_bank:
            pending.pop(0)

    return Report(cycles=len(trace), read_cycles=r_cycles, write_cycles=w_cycles,
                  host_cycles=h_cycles, aligned_writes=aligned, split_writes=split,
                  read_write_same_bank=same_bank, read_write_same_line=same_line,
                  write_blocked_by_read=blocked,
                  read_hits_pending_line=forwarded,
                  max_queue_depth=max([k for k, v in hist.items() if v] or [0]),
                  queue_overflow=overflow,
                  queue_histogram={k: v for k, v in hist.items() if v},
                  write_line_bytes=LINE)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="what a banked activation store costs")
    ap.add_argument("--trace", default=DEFAULT_TRACE)
    ap.add_argument("--banks", type=int, default=BANKS)
    ap.add_argument("--queue", type=int, default=8)
    args = ap.parse_args(argv)

    if not os.path.exists(args.trace):
        print(f"  no trace at {args.trace}")
        print("  run: python3 hardware/act_trace_dump.py")
        return 1

    trace = read_trace(args.trace)
    rep = analyse(trace, banks=args.banks, queue_depth=args.queue)
    print(f"  trace: {args.trace}  ({rep.cycles:,} cycles, {rep.write_line_bytes} words a line)")
    print(f"  banks {args.banks}, lines a bank {LINES_PER_BANK}, one access a bank a cycle")
    print()
    print(f"  wide reads        {rep.read_cycles:8,}   one line each, the DMA fill")
    print(f"  wide writes       {rep.write_cycles:8,}   {rep.aligned_writes:,} land in one line, "
          f"{rep.split_writes:,} straddle two")
    print(f"  host loads        {rep.host_cycles:8,}   read modify write during preload")
    print(f"  write blocked by read {rep.write_blocked_by_read:6,}   the bank was serving a line")
    print(f"  read/write same bank  {rep.read_write_same_bank:6,}   write waits a cycle")
    print(f"  read/write same line  {rep.read_write_same_line:6,}   read must take the write port's data")
    print(f"  reads served from the queue {rep.read_hits_pending_line:4,}")
    print(f"  queue depth needed    {rep.max_queue_depth:6d}   overflow {rep.queue_overflow}")
    print(f"  queue occupancy       {rep.queue_histogram}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
