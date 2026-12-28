"""The architecture representation Genesis evolves.

This is the typed layer between a search process and RTL. Nothing emits Verilog
that did not first exist as one of these objects, and nothing is admitted to the
pool that does not validate. The point is not bookkeeping: an untyped generator
can produce a million files nobody can read, and a design nobody can read cannot
be argued about, diffed, or reproduced.

The representation is deliberately shallow at this stage. It describes a compute
fabric as an array of processing elements plus the structure around them --
forwarding, skew buffering, accumulator organisation -- because that is exactly
the set of structures Generation 0 already contains. Structures that Gen 0 does
not contain (multiplier sharing, hierarchical accumulation, heterogeneous
elements) are added as *new typed fields with their own legality rules*, never as
a free-form string of Verilog.

Every legitimate architecture here has a canonical JSON form, and its hash is its
candidate id. Two people who describe the same machine get the same id, and a
report that names an id names exactly one machine.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Tuple

SCHEMA_VERSION = 1

# Fields the representation gained after Generation 0 was measured, and the value each of
# them has for Gen 0's machine. A field at this value is not part of a candidate's id.
GEN0_FIELD_VALUES = {("pe", "pipe"): "none", ("multiplex",): "none", ("port",): "gen0",
                     ("klen_build",): 0, ("taps_per_cycle",): 1}

# The closed vocabularies. A value outside these is not "unusual", it is invalid:
# the emitters have code paths for exactly these and no others.
# Which operand a PE forwards through itself, and which the array carries for it.
# Gen 0 forwards both. Each of the four combinations is a different machine.
PE_STYLES = ("fwd", "bcast_b", "bcast_a", "mac")
SKEW_STYLES = ("shift", "fifo", "ladder")
PIPE_STYLES = ("none", "prod")
# How many multipliers the array builds, per pair of columns.
MULTIPLEX = ("none", "share2")
# The port contract: the pin list plus the stimulus schedule that drives it. One contract,
# one bench that decides it. A structure that needs different pins needs a different
# contract, and a contract with no bench emitter cannot decide anything, so it is refused
# rather than emitted. Gen 0's contract is the reference bench in chip/tb/, unmodified.
PORT_CONTRACTS = ("gen0", "half_rate", "stream_out", "stream_burst", "stream_wide")
ACC_STYLES = ("per_pe",)
READOUTS = ("direct", "registered")
DATAFLOWS = ("output_stationary",)


class Illegal(Exception):
    """A description that cannot be built. Raised instead of emitting something wrong."""


@dataclass(frozen=True)
class PE:
    """One processing element.

    style -- which operand this element forwards onward, and which the array carries:
      fwd      -- forward both A and B through the element. Generation 0, operand for
                  operand: the hand written mac_pe.v.
      bcast_b  -- A is forwarded, B is carried in per-row delay registers in the array.
                  Fewer registers inside the PE, one chain more outside it.
      bcast_a  -- B is forwarded, A is carried in per-row delay registers. The mirror of
                  bcast_b: A is constant along a row and B constant down a column, so
                  either one can be hoisted, and the two are not the same machine.
      mac      -- neither operand is forwarded: the element is a multiplier and an
                  accumulator with no operand pipeline at all, and the array carries both
                  hops. The smallest element the port contract admits.

    pipe -- where the product is registered:
      none     -- the multiply sits on the accumulate path, as in Gen 0. This is the path
                  that decides the array's clock, so it is the one worth breaking.
      prod     -- the product is captured in a register and accumulated one cycle later:
                  a shorter multiply-to-accumulate path for one cycle of latency and
                  ACCW flip-flops per element.
    """

    width: int = 8
    acc_width: int = 32
    style: str = "fwd"
    pipe: str = "none"

    def validate(self) -> None:
        if self.style not in PE_STYLES:
            raise Illegal(f"pe.style {self.style!r} is not one of {PE_STYLES}")
        if self.pipe not in PIPE_STYLES:
            raise Illegal(f"pe.pipe {self.pipe!r} is not one of {PIPE_STYLES}")
        if not 1 <= self.width <= 32:
            raise Illegal(f"pe.width {self.width} outside 1..32")
        if self.acc_width < 2 * self.width:
            raise Illegal("pe.acc_width must hold a full product without truncation")

    # ------------------------------------------------ what the array must carry instead
    def forwards_a(self) -> bool:
        return self.style in ("fwd", "bcast_b")

    def forwards_b(self) -> bool:
        return self.style in ("fwd", "bcast_a")


@dataclass(frozen=True)
class Skew:
    """How the operand streams are delayed against each other at the array edge.

    shift  -- a chain of registers per lane, one per row or column, N stages deep for
              every lane. Gen 0, and it builds N stages per lane when only the first
              (lane-1) are ever read.
    fifo   -- the same delays expressed as a small circular buffer, which is what a
              memory compiler would produce. Same latency, different structure, so the
              cells move and the behaviour must not.
    ladder -- a chain per lane only as deep as that lane's delay needs: lane i has i
              stages, because lane i is read at stage i-1 and nothing else. The same
              wiring at the array edge with less storage behind it.
    """

    style: str = "shift"

    def validate(self) -> None:
        if self.style not in SKEW_STYLES:
            raise Illegal(f"skew.style {self.style!r} is not one of {SKEW_STYLES}")


@dataclass(frozen=True)
class Acc:
    """Accumulator organisation and how the result leaves the array.

    readout:
      direct     -- the accumulator drives the output port combinationally. Gen 0.
      registered -- the result is captured in an output register and out_valid is one
                    cycle later, so the accumulator to pin path is no longer in the
                    timing critical path. Same numbers out, one more cycle of latency.
    """

    style: str = "per_pe"
    width: int = 32
    readout: str = "direct"

    def validate(self) -> None:
        if self.style not in ACC_STYLES:
            raise Illegal(f"acc.style {self.style!r} is not one of {ACC_STYLES}")
        if self.readout not in READOUTS:
            raise Illegal(f"acc.readout {self.readout!r} is not one of {READOUTS}")
        if self.width < 8:
            raise Illegal("acc.width too narrow to hold a product")


@dataclass(frozen=True)
class Fabric:
    """The compute array as a structure, not as a parameter list."""

    rows: int = 8
    cols: int = 8
    dataflow: str = "output_stationary"
    pe: PE = field(default_factory=PE)
    skew: Skew = field(default_factory=Skew)
    acc: Acc = field(default_factory=Acc)
    # latency contract, in cycles, for klen taps on an N x N array. Gen 0's expression.
    # A candidate that changes the schedule must state its own, and the bench is
    # generated from this number rather than from the hand written testbench's constant.
    schedule: str = "wavefront"
    # multiplex:
    #   none    -- one multiplier per element. Every element works every cycle, so the
    #              array needs N*N multipliers and the wavefront advances a column a cycle.
    #   share2  -- one multiplier per pair of columns, the pair on alternate phases, so the
    #              wavefront advances a column every two cycles and half the multipliers
    #              never exist. Sharing costs a phase mux in front of every multiplier, a
    #              full-step register on every horizontal hop (the pair is anti-phase, so
    #              the hop is otherwise half a step) and an elastic buffer in front of the
    #              array, because a fabric that consumes one tap every two cycles has to
    #              absorb a stream that arrives one tap every cycle. All three costs are
    #              in the emitted RTL, so all three are in the mapped cell count.
    multiplex: str = "none"
    # port: which interface this fabric presents. "gen0" is the reference contract:
    # start, klen, in_valid, a_col, b_row in; c_flat, out_valid out; one tap per cycle.
    # Anything else is a different interface with its own generated bench, and is refused
    # here if no bench can be emitted for it.
    port: str = "gen0"
    # klen_build: the tile length this fabric is built for, or 0 for a runtime klen pin.
    # A streaming fabric wraps its tile counter, and a wrap needs a compile-time period: a
    # runtime divisor would be a divider in the control path of every element. So the
    # streaming contract fixes the tile length when the RTL is generated, and pays for the
    # throughput with a build-time parameter instead of a runtime one.
    klen_build: int = 0
    # taps_per_cycle: how many taps the port hands the array in one cycle. One is the
    # reference contract and every fabric built before generation 8. Two is the wide port:
    # each element forms two products a cycle, so the array needs two multipliers per
    # element and two operand paths through it, and a tile's taps arrive in half the cycles.
    # It is a field rather than a second port name because it changes the array, not only
    # the pin list.
    taps_per_cycle: int = 1

    def validate(self) -> None:
        if self.rows < 1 or self.cols < 1:
            raise Illegal("a fabric needs at least one processing element")
        if self.dataflow not in DATAFLOWS:
            raise Illegal(f"dataflow {self.dataflow!r} is not one of {DATAFLOWS}")
        self.pe.validate()
        self.skew.validate()
        self.acc.validate()
        if self.acc.width != self.pe.acc_width:
            raise Illegal("acc.width and pe.acc_width disagree")
        if self.schedule not in ("wavefront", "mult2"):
            raise Illegal(f"schedule {self.schedule!r} is not one of ('wavefront', 'mult2')")
        if self.multiplex not in MULTIPLEX:
            raise Illegal(f"multiplex {self.multiplex!r} is not one of {MULTIPLEX}")
        if self.port not in PORT_CONTRACTS:
            raise Illegal(
                f"port contract {self.port!r} is not one of {PORT_CONTRACTS}: a contract "
                "needs a bench emitter before a candidate can present it, because an "
                "interface nothing can decide is not a candidate")
        if (self.multiplex == "share2") != (self.schedule == "mult2"):
            # a half rate array and a half rate latency rule are one decision, not two
            raise Illegal("multiplex share2 and schedule mult2 must be set together")
        if self.multiplex == "share2":
            if self.rows & (self.rows - 1):
                raise Illegal(f"share2 needs a power of two fabric, N = {self.rows}")
            if self.pe.style != "fwd" or self.pe.pipe != "none":
                raise Illegal("share2 is only emitted for the forwarded, unpipelined element")
        if self.klen_build < 0 or self.klen_build > 4096:
            raise Illegal(f"klen_build {self.klen_build} outside 0..4096")
        if self.port == "stream_burst":
            # The burst readout hands out one anti-diagonal of accumulators per cycle, straight
            # out of the accumulator registers, so it needs no result registers at all -- but it
            # needs the element to be free of the pair structure, which only the full rate
            # fabric is. Stated as a refusal rather than an emitter that quietly rewrites the
            # half rate array into something its bench does not describe.
            if self.multiplex == "share2":
                raise Illegal("the burst readout is emitted for the full rate fabric only: it "
                              "reads the accumulator of one element per lane per cycle, and "
                              "the pair structure has two elements on one multiplier")
            if self.klen_build < 1:
                raise Illegal("the burst readout needs a build time klen, like every "
                              "streaming contract: its tile counter wraps")
            spread = 2 * max(self.rows, self.cols)
            if self.klen_build < spread:
                raise Illegal(f"the burst readout needs klen_build >= 2N = {spread} on this "
                              f"fabric: its burst is 2N-1 cycles long and has to fit inside "
                              f"one tile period (klen_build = {self.klen_build})")
        if self.taps_per_cycle not in (1, 2):
            raise Illegal(f"taps_per_cycle {self.taps_per_cycle} is not 1 or 2: the wide port "
                          "is emitted for two taps a cycle, and no other width has an emitter")
        if self.taps_per_cycle != 1 and self.port != "stream_wide":
            raise Illegal(f"two taps a cycle needs its own contract, not port "
                          f"{self.port!r}: the reference, half rate and streaming benches all "
                          "drive one tap per cycle, so the fabric would be decided by a bench "
                          "that does not describe it")
        if self.port == "stream_wide":
            # The wide port hands the array two taps a cycle, so a tile's klen taps arrive in
            # klen/2 cycles and the readout burst still has to fit inside one of those tiles.
            if self.taps_per_cycle != 2:
                raise Illegal("the wide port contract is two taps per cycle, and this fabric "
                              "declares taps_per_cycle = 1: the same pins at one tap a cycle "
                              "is the burst contract")
            if self.multiplex == "share2":
                raise Illegal("the wide port is emitted for the full rate fabric only: the "
                              "pair structure already shares one multiplier between two "
                              "elements, and a second product a cycle would need it twice")
            if self.pe.style != "fwd" or self.pe.pipe != "none":
                raise Illegal("the wide port is emitted for the forwarded, unpipelined "
                              "element only: it carries a second operand path through the "
                              "element, and the broadcast styles do not have one")
            if self.klen_build < 1:
                raise Illegal("the wide port needs a build time klen, like every streaming "
                              "contract: its tile counter wraps")
            if self.klen_build % 2:
                raise Illegal(f"the wide port's tile length is an even number of taps: two "
                              f"taps arrive a cycle, so half of {self.klen_build} is not a "
                              "number of cycles")
            steps = self.klen_build // 2
            spread = 2 * max(self.rows, self.cols)
            if steps < spread:
                raise Illegal(
                    f"the wide port needs klen_build >= 4N = {2 * spread} on this fabric (two "
                    f"taps a cycle): its tile period is klen/2 = {steps} cycles and the burst "
                    "readout is 2N-1 cycles long, so the readout has to fit inside the tile "
                    f"it belongs to (klen_build = {self.klen_build})")
        if self.port == "stream_out":
            if self.schedule not in ("wavefront", "mult2"):
                raise Illegal(
                    "the streaming contract is emitted for the wavefront and half rate "
                    "schedules only: its readout assumes every element finishes a tile's sum "
                    "inside one skew spread of the tile's first tap, which is what a "
                    "wavefront does")
            if self.multiplex not in ("none", "share2"):
                raise Illegal(f"no streaming emitter for multiplex {self.multiplex!r}")
            if self.klen_build < 1:
                raise Illegal("the streaming contract needs a build time klen: its tile "
                              "counter wraps, and a wrap with a runtime divisor is a divider "
                              "in every element's control path")
            spread = 2 * max(self.rows, self.cols)
            if self.klen_build < spread:
                # The readout hands out one pulse per tile period, and the elements finish a
                # tile's sum spread over the skew, first element's boundary to last. If the
                # period is shorter than that spread, the first element has already started
                # the tile after next when the last one finishes this one, and one pulse
                # cannot carry a consistent tile. The fix is a deeper output queue, which is
                # generation 6's problem -- not a quieter contract that silently returns a
                # mixture of two tiles.
                raise Illegal(
                    f"the streaming contract needs klen_build >= 2N = {spread} on this "
                    f"fabric: the elements finish one tile's sum spread over 2N-2 steps of "
                    f"skew, so the tile period needs the skew spread plus one step of slack "
                    f"before a single output pulse can carry a consistent tile. Below that "
                    f"the fix is an output queue, not a shorter period (klen_build = "
                    f"{self.klen_build})")
        elif self.port not in ("stream_out", "stream_burst", "stream_wide") \
                and self.klen_build:
            raise Illegal("klen_build is only meaningful for the streaming contracts")
        if self.port == "half_rate" and self.multiplex != "share2":
            # A half rate contract on a full rate fabric is a slower interface for nothing:
            # the contract exists because the fabric consumes half as often as the port
            # delivers, so it only means something where that is true.
            raise Illegal("the half_rate contract is only emitted for a half rate fabric "
                          "(multiplex share2)")

    def latency(self, klen: int) -> int:
        """Cycles from start pulse to out_valid, by contract."""
        return self.latency_at(max(self.rows, self.cols), klen)

    def latency_at(self, n: int, klen: int) -> int:
        """The same rule evaluated on an n by n array.

        It exists because the bench drives a 4 by 4 array while the cost is reported for
        the size the candidate claims, so "the latency the bench saw" and "the latency this
        architecture has" are two evaluations of one rule, not two numbers.
        """
        extra = (1 if self.pe.pipe == "prod" else 0) + \
                (1 if self.acc.readout == "registered" else 0)
        if getattr(self, "port", "gen0") in ("stream_out", "stream_burst", "stream_wide"):
            # Streaming changes the question: a tile does not have to finish before the next
            # one starts, so the tile's own latency no longer sets throughput. The number the
            # contract promises -- and the number to compare between generations -- is the
            # interval between finished tiles, which is the tap period and nothing else. On a
            # fabric that consumes a tap every cycle that period is one cycle, so the same
            # contract is worth twice as much there; the port speed is the whole difference.
            if self.taps_per_cycle > 1:
                # A wide port hands over two taps a cycle, so a tile of klen taps takes
                # klen/2 cycles to arrive and the interval is klen/2. The readout burst is
                # unchanged: it is one anti-diagonal per cycle, and the tile still has the
                # 2N-1 cycles it needs to hand the tile out.
                return klen // self.taps_per_cycle
            return (2 if self.multiplex == "share2" else 1) * klen
        if self.multiplex == "share2":
            # Every hop costs two cycles, so the fill and the drain double along with the
            # stream: the whole schedule runs at half rate, it is not just the streaming
            # phase that grows. On top of that the elastic buffer costs one step, because a
            # tap has to be written before it can be read.
            return 2 * (2 * n + klen - 2) + 2 + extra
        if self.schedule == "wavefront":
            return 2 * n + klen - 2 + extra
        if self.schedule == "mult2":
            # one multiplier serves two columns on alternate cycles, so the tap stream
            # takes twice as long to cross: the fill and drain are unchanged, the
            # streaming phase doubles
            return 2 * n + 2 * klen - 2 + extra
        raise Illegal(f"no latency rule for schedule {self.schedule!r}")

    def klen_limit(self, n: int) -> Optional[int]:
        """The longest klen this structure can accept from its port, if it has a limit.

        Gen 0's shift chains just shift, so a longer stream costs nothing. The half rate
        fabric of generation 3 buffers the port into the fabric, and an N deep buffer fed
        twice as fast as it is drained covers 2N - 2 taps -- beyond that the writer overtakes
        the reader. The number is arithmetic on the buffer and the rate, it is declared here,
        and `make genesis-contracts` measures it: a declaration that measurement contradicts
        is a bug in the declaration.
        """
        if self.multiplex == "share2" and getattr(self, "port", "gen0") == "gen0":
            return 2 * n - 2
        return None

    def latency_rule(self) -> str:
        """The rule as it is written on a report, derived from the fields, not copied."""
        if getattr(self, "port", "gen0") in ("stream_out", "stream_burst", "stream_wide"):
            if self.taps_per_cycle > 1:
                base = ("klen / 2 (tile period at two taps per cycle: the drain is gone and "
                        "the port hands over two taps a cycle, so a tile arrives in half the "
                        "cycles its taps would take one at a time)")
            else:
                base = ("2 x klen (tile period on a half rate port: the drain is gone and the "
                        "next tile starts at once)" if self.multiplex == "share2" else
                        "klen (tile period at one tap per cycle: the drain is gone and the "
                        "next tile starts at once)")
        elif self.multiplex == "share2":
            base = ("2 x (2N + klen - 2) + 2 tap register"
                    if getattr(self, "port", "gen0") == "half_rate"
                    else "2 x (2N + klen - 2) + 2 elastic buffer")
        else:
            base = {"wavefront": "2N + klen - 2", "mult2": "2N + 2*klen - 2"}.get(
                self.schedule)
        if base is None:
            raise Illegal(f"no latency rule for schedule {self.schedule!r}")
        if self.pe.pipe == "prod":
            base += " + 1 product register"
        if self.acc.readout == "registered":
            base += " + 1 readout"
        return base

    def port_shape(self) -> Dict[str, Tuple[int, int]]:
        """The port list every candidate must keep.

        One contract, so that one bench can drive any candidate. A structure that
        cannot be expressed behind this interface is a bigger research question than
        Generation 1 is ready for, and gets a new interface and a new bench rather than
        a quiet change to this one.
        """
        w, a = self.pe.width, self.acc.width
        n = max(self.rows, self.cols)
        return {
            "a_col": (n * w, n * w),
            "b_row": (n * w, n * w),
            "c_flat": (self.rows * self.cols * a, self.rows * self.cols * a),
        }


@dataclass(frozen=True)
class ArchSpec:
    """A whole candidate: the fabric, its lineage, and why it exists."""

    name: str
    fabric: Fabric = field(default_factory=Fabric)
    generation: int = 0
    parents: Tuple[str, ...] = ()
    mutation: str = "gen0 hand written 8x8 output stationary mesh"
    schema_version: int = SCHEMA_VERSION

    def validate(self) -> None:
        if self.schema_version != SCHEMA_VERSION:
            raise Illegal(f"schema version {self.schema_version} != {SCHEMA_VERSION}")
        if not self.name or not self.name[0].isalpha():
            raise Illegal("a candidate name must start with a letter")
        if any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in self.name):
            raise Illegal("a candidate name is lower case, digits and underscore only")
        self.fabric.validate()

    # ------------------------------------------------------------------ identity
    def structure(self) -> Dict[str, object]:
        """The part that decides what the hardware is. Lineage is not hardware.

        A field that the schema gained later and that sits at its Generation 0 value is
        left out of the id. That is not a convenience: "pipe absent" and "pipe none" are
        the same machine, so they must hash to the same id, while "pipe prod" is a
        different machine and must not. Without the rule, adding a field to the
        representation silently renames every design already measured, and a published id
        that stops resolving is worse than a field that is occasionally omitted.
        """
        f = asdict(self.fabric)
        for path, gen0_value in GEN0_FIELD_VALUES.items():
            parent = f
            for step in path[:-1]:
                parent = parent[step]
            if parent.get(path[-1]) == gen0_value:
                del parent[path[-1]]
        return f

    def canonical(self) -> str:
        return json.dumps(self.structure(), sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.sha1(self.canonical().encode()).hexdigest()[:12]

    def to_json(self) -> str:
        """The description as a file, with the same field-omission rule as the id.

        A field sitting at its Generation 0 value is left out here too. Otherwise every
        addition to the representation rewrites the stored description of every candidate
        ever measured, which changes the hash a bundle signed and makes an unchanged design
        look like it moved. Absent means "the Gen 0 value", in the id and in the file.
        """
        self.validate()
        body = {"fabric": self.structure(), "name": self.name,
                "generation": self.generation, "parents": list(self.parents),
                "mutation": self.mutation, "schema_version": self.schema_version,
                "digest": self.digest()}
        return json.dumps(body, indent=1, sort_keys=True)

    # ------------------------------------------------------------------- plumbing
    @staticmethod
    def from_dict(d: Dict[str, object]) -> "ArchSpec":
        f = d["fabric"]
        fabric = Fabric(
            rows=int(f["rows"]), cols=int(f["cols"]), dataflow=f["dataflow"],
            pe=PE(**{"width": f["pe"]["width"], "acc_width": f["pe"]["acc_width"],
                     "style": f["pe"]["style"],
                     "pipe": f["pe"].get("pipe", "none")}),
            skew=Skew(style=f["skew"]["style"]),
            acc=Acc(style=f["acc"]["style"], width=f["acc"]["width"],
                    readout=f["acc"].get("readout", "direct")),
            schedule=f.get("schedule", "wavefront"),
            multiplex=f.get("multiplex", "none"),
            port=f.get("port", "gen0"),
            klen_build=int(f.get("klen_build", 0)),
            taps_per_cycle=int(f.get("taps_per_cycle", 1)),
        )
        spec = ArchSpec(name=str(d["name"]), fabric=fabric,
                        generation=int(d.get("generation", 0)),
                        parents=tuple(d.get("parents", ())),
                        mutation=str(d.get("mutation", "")))
        spec.validate()
        return spec

    @staticmethod
    def from_json(text: str) -> "ArchSpec":
        return ArchSpec.from_dict(json.loads(text))

    def replace(self, name: str, mutation: str, **fabric_fields) -> "ArchSpec":
        """A child of this candidate: same lineage, one described difference."""
        f = asdict(self.fabric)
        for k, v in fabric_fields.items():
            if isinstance(v, dict) and isinstance(f.get(k), dict):
                f[k] = dict(f[k], **v)
            else:
                f[k] = v
        child = ArchSpec.from_dict(dict(name=name, fabric=f,
                                        generation=self.generation + 1,
                                        parents=(self.name,), mutation=mutation))
        child.validate()
        return child


def gen0() -> ArchSpec:
    """The architecture that already exists, described as data.

    Every field here is a fact about chip/rtl/systolic_array.v and chip/rtl/mac_pe.v,
    not a preference: 8 by 8, INT8 operands, INT32 accumulators, registered forward of
    both operands, shift register skew at the edge, output stationary.
    """
    spec = ArchSpec(
        name="gen0_mesh8x8",
        fabric=Fabric(rows=8, cols=8, dataflow="output_stationary",
                      pe=PE(width=8, acc_width=32, style="fwd"),
                      skew=Skew(style="shift"),
                      acc=Acc(style="per_pe", width=32),
                      schedule="wavefront"),
        generation=0,
        parents=(),
        mutation="the hand written 8x8 output stationary mesh, transcribed",
    )
    spec.validate()
    return spec


def describe(spec: ArchSpec) -> str:
    f = spec.fabric
    return (f"{spec.name}: {f.rows}x{f.cols} {f.dataflow} · pe {f.pe.style} "
            f"{f.pe.width}b·acc{f.pe.acc_width}"
            + ("" if f.pe.pipe == "none" else f"·{f.pe.pipe}")
            + f" · skew {f.skew.style} · acc {f.acc.style}"
            + ("" if f.acc.readout == "direct" else f"/{f.acc.readout}")
            + f" · sched {f.schedule} · {spec.digest()}")
