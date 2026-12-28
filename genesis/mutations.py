"""Typed structural mutations.

A mutation here is a named rewrite of one field of the architecture with a stated
precondition and a stated cost, not a random edit to a string. Three rules:

  * it must be expressible in the schema, or it raises Illegal and says why;
  * it must keep the port contract, so the same bench decides it;
  * it must say what it changed in hardware terms, because a mutation nobody can
    describe is not a result even when it wins.

Generation 1 offers only behaviour-preserving structural rewrites. That is a
deliberate floor, not the ceiling: a rewrite that changes behaviour cannot be
checked by the equivalence bench alone, so it needs the integer reference and its
own latency contract first, and internal/GENESIS_PLAN.md says when that lands.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Tuple

from genesis.schema import ArchSpec, Illegal


def skew_to_fifo(parent: ArchSpec) -> ArchSpec:
    """Delay lines: register chain -> circular buffer, the shape a compiler emits."""
    if parent.fabric.skew.style == "fifo":
        raise Illegal("skew is already a fifo")
    n = parent.fabric.rows
    if n & (n - 1):
        raise Illegal(f"fifo skew needs a power of two width, N = {n}")
    return parent.replace("g1_fifo_" + parent.name, 
                          "skew delay lines rebuilt as per-lane circular buffers; "
                          "same delays, different structure",
                          skew={"style": "fifo"})


def bcast_b(parent: ArchSpec) -> ArchSpec:
    """Weight path: forwards inside every PE -> per-row delay registers in the array."""
    style = parent.fabric.pe.style
    if style in ("bcast_b", "mac"):
        raise Illegal("B is already broadcast")
    return parent.replace("g1_bcastb_" + parent.name,
                          "B operand moved out of the element and into per-row delay "
                          "registers: one register fewer per PE, one chain per array",
                          pe={"style": "mac" if style == "bcast_a" else "bcast_b"})


def bcast_a(parent: ArchSpec) -> ArchSpec:
    """Activation path: forwards inside every PE -> row delay registers in the array.

    The mirror of bcast_b, and not the same machine: A is constant along a row and B is
    constant down a column, so each can be hoisted independently and each moves a
    different register out of the element.
    """
    style = parent.fabric.pe.style
    if style in ("bcast_a", "mac"):
        raise Illegal("A is already broadcast")
    return parent.replace("g2_bcasta_" + parent.name,
                          "A operand moved out of the element and into row delay registers: "
                          "the mirror of the weight broadcast, trading the same register "
                          "in the other direction",
                          pe={"style": "mac" if style == "bcast_b" else "bcast_a"})


def pipe_pe(parent: ArchSpec) -> ArchSpec:
    """Element internals: register the product, accumulate one cycle later."""
    if parent.fabric.pe.pipe == "prod":
        raise Illegal("the product is already registered")
    return parent.replace("g2_pipe_" + parent.name,
                          "the product is registered inside the element and accumulated a "
                          "cycle later: the multiply-to-accumulate path stops deciding "
                          "the clock, at one cycle of latency and ACCW flip-flops per "
                          "element",
                          pe={"pipe": "prod"})


def skew_ladder(parent: ArchSpec) -> ArchSpec:
    """Delay lines: N stages per lane -> only the i stages lane i is ever read at."""
    if parent.fabric.skew.style == "ladder":
        raise Illegal("the delay lines are already cut to length")
    return parent.replace("g2_ladder_" + parent.name,
                          "each lane's delay chain cut to the depth that lane is read at "
                          "(lane i needs i stages, not N): the same edge wiring with less "
                          "storage behind it",
                          skew={"style": "ladder"})


def out_register(parent: ArchSpec) -> ArchSpec:
    """Readout: accumulator drives the pin -> one output register, out_valid one cycle later."""
    if parent.fabric.acc.readout == "registered":
        raise Illegal("the readout is already registered")
    return parent.replace("g1_outreg_" + parent.name,
                          "an output register between the accumulators and the pin, with "
                          "out_valid one cycle later: one pipeline stage bought for one "
                          "cycle of latency",
                          acc={"readout": "registered"})


def skew_to_shift(parent: ArchSpec) -> ArchSpec:
    if parent.fabric.skew.style == "shift":
        raise Illegal("skew is already a shift chain")
    return parent.replace("g1_shift_" + parent.name,
                          "delay lines rebuilt as register chains",
                          skew={"style": "shift"})


def mult_share2(parent: ArchSpec) -> ArchSpec:
    """Multipliers: one per element -> one per pair of columns, on alternate phases.

    The largest structure in the array is the multiplier, so this is the only rewrite in
    the set that can move the cell count by thousands rather than tens. What it buys is
    paid for three times over, and all three payments are in the emitted hardware rather
    than in an estimate: a phase mux in front of every multiplier, a full step register on
    every horizontal hop to undo the half step that anti-phase neighbours introduce, and an
    elastic input buffer per lane, because a fabric that consumes a tap every two cycles
    has to absorb a port that presents a tap every cycle.
    """
    if parent.fabric.multiplex == "share2":
        raise Illegal("the multipliers are already shared")
    return parent.replace("g3_share2_" + parent.name,
                          "one multiplier serves two columns on alternate phases: half the "
                          "multipliers, twice the cycles per wavefront step, plus the "
                          "operand mux, the hop registers and the elastic input buffer "
                          "that sharing costs",
                          multiplex="share2", schedule="mult2")


def half_rate_port(parent: ArchSpec) -> ArchSpec:
    """The port contract: one tap per cycle -> one tap every two cycles.

    Not a hardware change at all, and that is the point. The half rate fabric of generation 3
    consumes one tap per step, and it was paying for an elastic input buffer per lane to
    absorb a port that delivers twice as fast. Rewriting the *contract* instead of the
    silicon means the driver holds each tap for two cycles, and the buffer has nothing to do:
    one register per lane, sampled on the step edge, is the whole interface. The depth, the
    write pointer, the read pointer, the mask and the empty flag all leave the hardware, and
    the klen limit that the buffer imposed leaves with them.

    The cost is real and is not hidden: a customer's driver has to speak the slower protocol,
    and this candidate cannot be decided by the reference bench, which presents a tap every
    cycle. It is decided by the bench generated for its own contract, and the record says so.
    """
    if parent.fabric.port == "half_rate":
        raise Illegal("this candidate already presents the half rate contract")
    if parent.fabric.multiplex != "share2":
        raise Illegal("the half rate contract only means anything on a half rate fabric: "
                      "apply mult_share2 first, or the interface is slower for nothing")
    return parent.replace(
        "g4_halfrate_" + parent.name,
        "the port holds each tap for two cycles so the fabric that consumes one tap per step "
        "needs no elastic buffer at all: one register per lane replaces the buffer, the "
        "write and read pointers and the empty flag, and the klen limit the buffer imposed "
        "goes with them -- paid for by a slower driver protocol and by needing a generated "
        "bench instead of the reference one",
        port="half_rate")


def stream_output(parent: ArchSpec, klen: int = 0) -> ArchSpec:
    """The output contract: the array streams finished tiles instead of draining a window.

    Today a tile is a window: the port fills the array, the array accumulates, then the array
    drains, and only the last step of that schedule carries a result. The output contract
    deletes the drain instead of rearranging it. One start pulse, then taps that never stop;
    every element accumulates on every step with its own window, and at its own boundary it
    moves the finished sum into a result register and seeds the next window with the product
    that just arrived. The tile period becomes a build time constant -- the counter wraps,
    which is one comparator, where a runtime divisor would be a divider in every element's
    control path -- so the tile length is fixed when the fabric is built.

    Where it is worth the most is the fabric that consumes a tap every cycle: there the tile
    period is one cycle per tap, so the same contract doubles the throughput it buys on a
    half rate fabric. The port speed is the only difference between the two.

    What it costs, on the record: the period has to be at least 2N steps. The elements
    finish one tile's sum spread over 2N-2 steps of skew, and one output pulse per period
    needs the skew spread plus a step of slack before it can carry a consistent tile. Below
    that, a shorter period silently mixes two tiles, so it is refused -- the fix at that
    point is an output queue, which is a different generation's work.
    """
    f = parent.fabric
    if f.port == "stream_out":
        raise Illegal("this candidate already streams its tiles")
    n = max(f.rows, f.cols)
    kle = int(klen) or 2 * n
    return parent.replace(
        "g5_stream_" + parent.name,
        "the output contract: finished tiles stream out on the tap period instead of the "
        "array draining a window, so the drain phase leaves the schedule and the tile "
        "interval becomes a build time constant -- paid for by a fixed tile length and by "
        "needing a generated bench that does not wait for a drain",
        port="stream_out", klen_build=kle)


def burst_readout(parent: ArchSpec) -> ArchSpec:
    """The burst readout: the streaming contract stops paying for a capture array.

    A generation 6 element captures its finished sum into a result register and then seeds the
    next window, so every element holds two wide registers: the accumulator and the capture.
    Only one of them is on the bus at a time, and which one is decided by the element's own
    position, not by the data: element (i, j) is finished on step i + j of the period, so the
    bus can read the accumulator through a comparator instead of a bank of registers.

    That deletes N x N x acc_width flip flops from a klen 16 fabric, which is 2,048 of them on
    the 8x8 mesh. What it costs: the tap that closes a window no longer writes to a capture
    register, so the readout and the seed share the same edge, and the period still has to be
    at least 2N steps -- the readout burst walks one anti-diagonal per step, and below 2N the
    burst does not fit inside the tile it belongs to.
    """
    f = parent.fabric
    if f.port == "stream_burst":
        raise Illegal("this candidate already reads its tiles out in a burst")
    if f.port != "stream_out":
        raise Illegal("the burst readout refines the streaming contract, so it needs a "
                      "streaming parent")
    if f.multiplex == "share2":
        raise Illegal("the burst readout is emitted for the full rate fabric only")
    n = max(f.rows, f.cols)
    kle = int(getattr(f, "klen_build", 0) or 0) or 2 * n
    return parent.replace(
        "g7_burst_" + parent.name,
        "the burst readout: a finished sum is read straight from the accumulator on the step "
        "that element's skew image falls on, so the per element capture register and the "
        "second read port both go, and a tile costs the same interval with fewer registers "
        "-- paid for by needing the period to hold the whole 2N-1 step readout",
        port="stream_burst", klen_build=kle)


def wide_port(parent: ArchSpec) -> ArchSpec:
    """The wide port: two taps a cycle, so a tile arrives in half the cycles.

    Generation 7 landed on the port's own rate. One tap a cycle is what the reference
    contract hands over, and no schedule or readout can go faster than the thing feeding it,
    so the only lever left on the fast end is to hand over more than one tap at a time.

    This candidate does exactly that and nothing else. Two taps arrive each cycle, so every
    element forms two products and adds the pair into the accumulator its window already had.
    The window is still klen taps: it is just klen/2 cycles long. The tile, its period in
    steps, the burst readout and the contract's refusals are all unchanged, which is why the
    cells this costs are arithmetic rather than machinery.

    The tile length doubles with the port, so that the period in cycles does not change: the
    readout burst is 2N-1 cycles long and still has to fit inside the tile it hands out.
    """
    f = parent.fabric
    if int(getattr(f, "taps_per_cycle", 1)) > 1 or f.port == "stream_wide":
        raise Illegal("this candidate already has a wide port")
    if f.port != "stream_burst":
        raise Illegal("the wide port is built on the burst readout: it repeats generation 7's "
                      "readout with two taps a cycle, so it needs a burst parent")
    n = max(f.rows, f.cols)
    kle = 2 * int(f.klen_build or 2 * n)
    return parent.replace(
        "g8_wide_" + parent.name,
        "the wide port: two taps and two operand pairs a cycle, so every element forms two "
        "products and adds the pair into the accumulator its window already had, and a tile "
        "arrives in half the cycles -- paid for by a second multiplier per element and a "
        "second operand path through the array",
        port="stream_wide", taps_per_cycle=2, klen_build=kle)


def ladder_stream(parent: ArchSpec) -> ArchSpec:
    """The skew chains cut to the depth each lane uses, on a fabric that never stops.

    Generation 2 cut the ladders on the plain fabric: lane i is read at stage i-1 and nothing
    else, so lane i needs i stages rather than N, and the rewrite is worth whatever the mapper
    was not already deleting. It was never composed with the streaming contracts, because
    every streaming candidate since generation 5 was built from the uncut baseline, and the
    streaming array changes the question: nothing is gated by a countdown any more, so the
    chains advance every cycle the array does.

    This candidate composes them and measures the composition rather than assuming it. The
    schedule, the tile, the interval and the readout are untouched: the only difference is how
    the operand delays are stored.
    """
    f = parent.fabric
    if f.skew.style == "ladder":
        raise Illegal("this candidate already cuts its skew chains")
    if getattr(f, "port", "gen0") not in ("stream_out", "stream_burst", "stream_wide"):
        raise Illegal("this rewrite composes with a streaming contract: the countdown a windowed "
                      "fabric gates its chains with is what makes the composition a question")
    return parent.replace(
        "g9_ladder_" + parent.name,
        "the skew chains cut to the depth each lane reads, composed with the streaming "
        "contract: the same interval and the same readout, with less storage at the array edge "
        "if the mapper was not already deleting the stages nobody reads",
        skew={"style": "ladder"})


def crossover(a: ArchSpec, b: ArchSpec, name: str) -> ArchSpec:
    """Combine two parents field by field.

    The fields are independent by construction in this schema, so a crossover is a
    legal architecture by construction too; what it is not is guaranteed to be new,
    which is why the caller compares digests before admitting it.
    """
    fa, fb = a.fabric, b.fabric
    child = ArchSpec.from_dict(dict(
        name=name, generation=max(a.generation, b.generation) + 1,
        parents=(a.name, b.name),
        mutation=f"crossover of {a.name} and {b.name}: pe {fb.pe.style} from the second, "
                 f"skew {fb.skew.style} from the second",
        fabric=dict(rows=fa.rows, cols=fa.cols, dataflow=fa.dataflow,
                    pe={"width": fb.pe.width, "acc_width": fb.pe.acc_width,
                        "style": fb.pe.style},
                    skew={"style": fb.skew.style},
                    acc={"style": fb.acc.style, "width": fb.acc.width},
                    schedule=fa.schedule),
    ))
    return child


# name -> (operator, what it costs in hardware terms)
MUTATIONS: Dict[str, Tuple[Callable[..., ArchSpec], str]] = {
    "bcast_b": (bcast_b, "the B hop moves from the element into the array: fewer PE "
                         "registers, more array wiring"),
    "bcast_a": (bcast_a, "the A hop moves from the element into the array: the mirror of "
                         "the weight broadcast"),
    "out_register": (out_register, "one output register after the accumulators: one "
                                   "pipeline stage, one more cycle of latency"),
    "pipe_pe": (pipe_pe, "the product register inside the element: a shorter multiply to "
                         "accumulate path for one cycle of latency"),
    "ladder_stream": (ladder_stream,
                      "the cut skew chains composed with a streaming contract: the same "
                      "interval and readout with less storage at the array edge, worth what "
                      "the mapper was not already deleting"),
    "skew_ladder": (skew_ladder, "delay chains cut to the depth each lane is read at: "
                                 "less storage, identical wiring at the edge"),
    "stream_output": (stream_output,
                      "nothing stops between tiles: each element captures its own finished "
                      "sum into a result register and the drain phase disappears, so a tile "
                      "costs the tap period rather than the full latency"),
    "wide_port": (wide_port,
                  "two taps a cycle instead of one: a second multiplier and a second operand "
                  "path in every element, buying twice the taps per tile period at the same "
                  "period in cycles"),
    "half_rate_port": (half_rate_port,
                       "the port contract holds each tap for two cycles, which deletes the "
                       "elastic input buffer a half rate fabric would otherwise need, and "
                       "the klen limit that came with it"),
    "burst_readout": (burst_readout,
                      "the capture register goes: an element is read straight out of its "
                      "accumulator on the step its diagonal falls on, so a tile costs the "
                      "same interval with N squared fewer result registers"),
    "mult_share2": (mult_share2, "one multiplier per pair of columns on alternate phases: "
                                 "half the multipliers, twice the cycles per step, and the "
                                 "buffer, mux and hop registers that it costs"),
}

# Not offered yet, and the reason is part of the record
DEFERRED: Dict[str, str] = {
    "skew_to_fifo": "circular-buffer delay lines: emitted, and it fails the Generation 0 "
                    "bench with 2,730 mismatches. A real defect in the emitter, recorded "
                    "in reports/genesis/candidates/ and not shipped; the structures it "
                    "would add are not worth a generator bug that hides in a search.",
    "cluster_acc": "hierarchical accumulation across a sub-array: changes the accumulate "
                   "tree, needs a partial-sum port and a new interface",
    "hetero_pe": "elements of different width in one array: needs a typed per-cell map "
                 "and a mixed-precision reference",
}


def apply(name: str, parent: ArchSpec, **kw) -> List[ArchSpec]:
    """Apply one named mutation; raise Illegal if the parent cannot take it.

    `kw` exists for the mutations whose parameter is the point -- the streaming contract's
    tile length is chosen when the fabric is built, so it is an argument, not a default
    hidden inside the operator.
    """
    if name not in MUTATIONS:
        raise Illegal(f"no mutation named {name!r}; offered: {sorted(MUTATIONS)}")
    op, _why = MUTATIONS[name]
    return [op(parent, **kw)]


def offered() -> List[str]:
    return sorted(MUTATIONS)
