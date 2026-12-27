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

# The closed vocabularies. A value outside these is not "unusual", it is invalid:
# the emitters have code paths for exactly these and no others.
PE_STYLES = ("fwd", "bcast_b")
SKEW_STYLES = ("shift", "fifo")
ACC_STYLES = ("per_pe",)
READOUTS = ("direct", "registered")
DATAFLOWS = ("output_stationary",)


class Illegal(Exception):
    """A description that cannot be built. Raised instead of emitting something wrong."""


@dataclass(frozen=True)
class PE:
    """One processing element.

    style:
      fwd      -- multiply, accumulate, and register both operands forward. This is the
                  hand written mac_pe.v of Generation 0, operand for operand.
      bcast_b  -- the same arithmetic, but the B operand is broadcast from the edge with
                  per-row delay registers instead of being forwarded through every PE.
                  Fewer registers inside the PE, more outside it; whether that is a win is
                  a measurement, not an assumption.
    """

    width: int = 8
    acc_width: int = 32
    style: str = "fwd"

    def validate(self) -> None:
        if self.style not in PE_STYLES:
            raise Illegal(f"pe.style {self.style!r} is not one of {PE_STYLES}")
        if not 1 <= self.width <= 32:
            raise Illegal(f"pe.width {self.width} outside 1..32")
        if self.acc_width < 2 * self.width:
            raise Illegal("pe.acc_width must hold a full product without truncation")


@dataclass(frozen=True)
class Skew:
    """How the operand streams are delayed against each other at the array edge.

    shift -- a chain of registers per lane, one per row or column. Gen 0.
    fifo  -- the same delays expressed as a small circular buffer, which is what a
             memory compiler would produce. Same latency, different structure, so the
             cells move and the behaviour must not.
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

    def latency(self, klen: int) -> int:
        """Cycles from start pulse to out_valid, by contract."""
        n = max(self.rows, self.cols)
        if self.schedule == "wavefront":
            return 2 * n + klen - 2
        if self.schedule == "mult2":
            # one multiplier serves two columns on alternate cycles, so the tap stream
            # takes twice as long to cross: the fill and drain are unchanged, the
            # streaming phase doubles
            return 2 * n + 2 * klen - 2
        raise Illegal(f"no latency rule for schedule {self.schedule!r}")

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
        """The part that decides what the hardware is. Lineage is not hardware."""
        f = asdict(self.fabric)
        return f

    def canonical(self) -> str:
        return json.dumps(self.structure(), sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.sha1(self.canonical().encode()).hexdigest()[:12]

    def to_json(self) -> str:
        self.validate()
        return json.dumps(dict(asdict(self), digest=self.digest()), indent=1, sort_keys=True)

    # ------------------------------------------------------------------- plumbing
    @staticmethod
    def from_dict(d: Dict[str, object]) -> "ArchSpec":
        f = d["fabric"]
        fabric = Fabric(
            rows=int(f["rows"]), cols=int(f["cols"]), dataflow=f["dataflow"],
            pe=PE(**{"width": f["pe"]["width"], "acc_width": f["pe"]["acc_width"],
                     "style": f["pe"]["style"]}),
            skew=Skew(style=f["skew"]["style"]),
            acc=Acc(style=f["acc"]["style"], width=f["acc"]["width"],
                    readout=f["acc"].get("readout", "direct")),
            schedule=f.get("schedule", "wavefront"),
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
            f"{f.pe.width}b·acc{f.pe.acc_width} · skew {f.skew.style} · "
            f"acc {f.acc.style} · sched {f.schedule} · {spec.digest()}")
