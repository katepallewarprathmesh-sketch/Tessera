#!/usr/bin/env python3
"""Phase 9: static timing analysis, because there is no OpenSTA on this machine.

The situation, stated plainly, because this project has been claiming no frequency
for several phases and the reason matters:

  OpenSTA      not installed, `pip download opensta` has no distribution, and there is
               no package manager index that carries it here
  Yosys `sta`  exists, takes no liberty argument (`help sta` shows the options), so the
               mapped cells come out unrecognised and it reports no timing paths
  Verilator    will not give you delay
  ABC          maps for a target delay but reports delay in its own abstract units

So this file is a timing engine: parse the Liberty, propagate arrival times and slews
through the mapped netlist, check setup and hold at every flip flop, and report the
critical path and the highest period-free clock frequency.

What it models
  - Liberty NLDM cell delay and output transition tables, bilinear interpolation with
    clamping at the table edges, per timing arc, per pin transition, honouring
    positive and negative unateness
  - input pin capacitance as the load on every net, summed over all sinks
  - setup and hold constraint tables from the library, indexed by data slew and clock
    slew
  - ideal clock: no insertion delay, no skew, no jitter. There is no clock tree here,
    and pretending to model one would be inventing a number

What it does not model, and what that costs
  - wire delay and coupling: nets are zero delay, so this is optimistic on a real
    floorplan. It is an upper bound on frequency, not a signoff number.
  - cross talk, OCV, on chip variation, temperature corners: one corner only, the
    typical one the library is named for.

Validation, because an unvalidated timing tool is a random number generator: see
validate() in this file and the checks in tests/test_all.py. It reproduces the
library's own table entries exactly at grid points, it is monotone in load and slew,
its slack scales exactly with clock period as it must, and on a hand-built chain of
inverters it agrees with the sum of the library table lookups computed independently.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIBERTY = os.environ.get("SKY130_LIB",
                         os.path.expanduser("~/.cache/pdk/sky130_hd.lib"))


# -----------------------------------------------------------------------------
# Liberty parsing: only what timing needs
# -----------------------------------------------------------------------------
@dataclass
class Table:
    index_1: List[float]
    index_2: List[float]
    values: List[List[float]]

    def at(self, i1: float, i2: float) -> float:
        """Bilinear interpolation with clamping at the edges."""
        x1, x2 = self.index_1, self.index_2
        j = _bracket(x1, i1)
        k = _bracket(x2, i2)
        xa, xb = x1[j], x1[min(j + 1, len(x1) - 1)]
        ya, yb = x2[k], x2[min(k + 1, len(x2) - 1)]
        va = self.values[j][k]
        if xb == xa and yb == ya:
            return va
        fx = 0.0 if xb == xa else (i1 - xa) / (xb - xa)
        fy = 0.0 if yb == ya else (i2 - ya) / (yb - ya)
        fx = min(max(fx, 0.0), 1.0)
        fy = min(max(fy, 0.0), 1.0)
        vab = self.values[min(j + 1, len(x1) - 1)][k]
        vba = self.values[j][min(k + 1, len(x2) - 1)]
        vbb = self.values[min(j + 1, len(x1) - 1)][min(k + 1, len(x2) - 1)]
        return ((1 - fx) * (1 - fy) * va + fx * (1 - fy) * vab
                + (1 - fx) * fy * vba + fx * fy * vbb)


def _bracket(axis: List[float], x: float) -> int:
    for i in range(len(axis) - 1):
        if x <= axis[i + 1]:
            return i
    return len(axis) - 2 if len(axis) > 1 else 0


@dataclass
class Arc:
    related_pin: str
    sense: str                       # positive_unate, negative_unate, non_unate
    delay: Dict[str, Table] = field(default_factory=dict)      # cell_rise / cell_fall
    trans: Dict[str, Table] = field(default_factory=dict)      # rise/fall_transition
    ctype: str = ""                  # setup_rising, hold_rising, ...


@dataclass
class Cell:
    name: str
    area: float = 0.0
    pins: Dict[str, Dict[str, object]] = field(default_factory=dict)
    arcs: Dict[str, List[Arc]] = field(default_factory=dict)        # output pin -> arcs
    cons: Dict[str, List[Arc]] = field(default_factory=dict)        # input pin -> constraint arcs
    clock_pin: Optional[str] = None
    is_ff: bool = False

    @property
    def inputs(self) -> List[str]:
        return [p for p, d in self.pins.items() if d.get("direction") == "input"]

    @property
    def outputs(self) -> List[str]:
        return [p for p, d in self.pins.items() if d.get("direction") == "output"]


class LibertyParser:
    """A small Liberty reader. Enough for NLDM delay and constraint tables."""

    def __init__(self, path: str = LIBERTY, only: Optional[set] = None) -> None:
        self.path = path
        self.only = only
        self.cells: Dict[str, Cell] = {}
        self.t0 = time.time()

    # ---- lexer -----------------------------------------------------------
    _LEX = re.compile(
        r'\s*(?://[^\n]*)|'
        r'\s*(?P<word>[A-Za-z_][\w.\[\]]*)|'
        r'\s*(?P<str>"[^"]*")|'
        r'\s*(?P<num>[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)|'
        r'\s*(?P<punct>[(){}:;,])|'
        r'\s*(?P<other>\S)')

    def _tokens(self, text: str):
        pos = 0
        n = len(text)
        while pos < n:
            m = self._LEX.match(text, pos)
            if not m:
                break
            pos = m.end()
            if m.group("word"):
                yield ("w", m.group("word"))
            elif m.group("str"):
                yield ("s", m.group("str")[1:-1])
            elif m.group("num"):
                yield ("n", m.group("num"))
            elif m.group("punct"):
                yield ("p", m.group("punct"))

    def parse(self) -> "LibertyParser":
        text = open(self.path, "r", errors="ignore").read()
        toks = self._tokens(text)
        self._walk(toks)
        return self

    def _walk(self, toks) -> None:
        """Consume the token stream, acting on cell groups and skipping the rest."""
        for kind, val in toks:
            if kind == "w" and val == "cell":
                self._cell(toks)
            elif kind == "p" and val == "}":
                continue

    @staticmethod
    def _open(toks) -> bool:
        """Consume up to and including the group's opening brace."""
        for kind, val in toks:
            if kind == "p" and val == "{":
                return True
        return False

    def _cell(self, toks) -> None:
        name = None
        for kind, val in toks:                       # the cell's name in parentheses
            if kind == "s":
                name = val
                break
            if kind == "p" and val == "{":
                break
        if name is None or not self._open(toks):
            return
        take = self.only is None or name in self.only
        cell = Cell(name=name)
        depth = 1
        for kind, val in toks:
            if kind == "p" and val == "{":
                depth += 1
            elif kind == "p" and val == "}":
                depth -= 1
                if depth == 0:
                    break
            elif kind == "w" and val == "pin" and depth == 1:
                self._pin(toks, cell, take)
            elif kind == "w" and val == "area" and take:
                val2 = self._simple_value(toks)
                if val2 is not None:
                    cell.area = val2
        if take:
            self.cells[name] = cell
            cell.is_ff = any(a.ctype.startswith(("setup", "hold"))
                             for arcs in cell.cons.values() for a in arcs)

    def _simple_value(self, toks) -> Optional[float]:
        for kind, val in toks:
            if kind == "n":
                return float(val)
            if kind == "p" and val in (";", "}"):
                return None
        return None

    def _pin(self, toks, cell: Cell, take: bool) -> None:
        pname = None
        for kind, val in toks:
            if kind == "s":
                pname = val
                break
            if kind == "p" and val == "{":
                break
        if pname is None or not self._open(toks):
            return
        info: Dict[str, object] = dict(cap=0.0, direction="")
        arcs: List[Arc] = []
        cons: List[Arc] = []
        depth = 1
        for kind, val in toks:
            if kind == "p" and val == "{":
                depth += 1
            elif kind == "p" and val == "}":
                depth -= 1
                if depth == 0:
                    break
            elif kind == "w" and depth == 1:
                if val == "direction":
                    for k2, v2 in toks:
                        if k2 == "s":
                            info["direction"] = v2
                            break
                        if k2 == "p" and v2 == ";":
                            break
                elif val == "capacitance":
                    v3 = self._simple_value(toks)
                    if v3 is not None:
                        info["cap"] = v3
                elif val == "clock":
                    for k2, v2 in toks:
                        if k2 == "s":
                            if v2 == "true":
                                cell.clock_pin = pname
                            break
                        if k2 == "p" and v2 == ";":
                            break
                elif val == "timing":
                    arc = self._timing(toks)
                    if arc is not None and take:
                        # only setup and hold arc are constraints; a combinational
                        # cell also declares timing_type combinational and that is a
                        # delay arc
                        if arc.ctype.startswith(("setup", "hold", "recovery",
                                                 "removal", "min_pulse")):
                            cons.append(arc)
                        else:
                            arcs.append(arc)
        if take:
            cell.pins[pname] = info
            if arcs:
                cell.arcs[pname] = arcs
            if cons:
                cell.cons[pname] = cons

    def _timing(self, toks) -> Optional[Arc]:
        if not self._open(toks):
            return None
        arc = Arc(related_pin="", sense="non_unate")
        depth = 1
        for kind, val in toks:
            if kind == "p" and val == "{":
                depth += 1
            elif kind == "p" and val == "}":
                depth -= 1
                if depth == 0:
                    break
            elif kind == "w" and depth == 1:
                if val == "related_pin":
                    for k2, v2 in toks:
                        if k2 == "s":
                            arc.related_pin = v2
                            break
                        if k2 == "p" and v2 == ";":
                            break
                elif val == "timing_sense":
                    for k2, v2 in toks:
                        if k2 == "s":
                            arc.sense = v2
                            break
                        if k2 == "p" and v2 == ";":
                            break
                elif val == "timing_type":
                    for k2, v2 in toks:
                        if k2 == "s":
                            arc.ctype = v2
                            break
                        if k2 == "p" and v2 == ";":
                            break
                elif val in ("cell_rise", "cell_fall", "rise_transition",
                             "fall_transition", "rise_constraint", "fall_constraint"):
                    tbl = self._table(toks)
                    if tbl is not None:
                        if val.startswith("cell_"):
                            arc.delay[val[5:]] = tbl
                        elif val.endswith("_transition"):
                            arc.trans[val.split("_")[0]] = tbl
                        else:
                            arc.delay[val] = tbl
        if not arc.related_pin:
            return None
        return arc

    def _table(self, toks) -> Optional[Table]:
        if not self._open(toks):
            return None
        i1: List[float] = []
        i2: List[float] = []
        vals: List[List[float]] = []
        depth = 1
        for kind, val in toks:
            if kind == "p" and val == "{":
                depth += 1
            elif kind == "p" and val == "}":
                depth -= 1
                if depth == 0:
                    break
            elif kind == "w" and depth == 1 and val in ("index_1", "index_2", "values"):
                # each string inside values(...) is one row of the table
                rows: List[List[float]] = []
                current: List[float] = []
                for k2, v2 in toks:
                    if k2 == "s":
                        current.append([float(x) for x in re.findall(
                            r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", v2)])
                    if k2 == "p" and v2 == ";":
                        break
                if val in ("index_1", "index_2"):
                    nums = [n for row in current for n in row]
                    if val == "index_1":
                        i1 = nums
                    else:
                        i2 = nums
                else:
                    vals = [row for row in current]
        if not i1 or not i2 or not vals:
            return None
        # values() gives one string per index_1 point
        grid = [row if len(row) == len(i2) else row[:len(i2)] for row in vals]
        if len(grid) != len(i1):
            return None
        return Table(i1, i2, grid)


# -----------------------------------------------------------------------------
# the netlist
# -----------------------------------------------------------------------------
def _bit(b) -> bool:
    """A net bit is a driver number, or a constant/unconnected marker to be skipped."""
    return isinstance(b, int) and b > 1


class Netlist:
    def __init__(self, path: str, top: Optional[str] = None) -> None:
        data = json.load(open(path))
        mods = data["modules"]
        if top and top in mods:
            mod = mods[top]
        else:
            # blackboxed macros come back as empty modules; the real one is biggest
            mod = max(mods.values(), key=lambda m: len(m.get("cells", {})))
        self.cells = mod["cells"]
        self.ports = mod["ports"]
        self.nets: Dict[int, List[Tuple[str, str, str]]] = {}   # net -> (cell, port, dir)
        self.net_bits: Dict[int, int] = {}
        for cname, c in self.cells.items():
            for pname, bits in c["connections"].items():
                for b in bits:
                    if not _bit(b):
                        continue
                    self.nets.setdefault(b, []).append((cname, pname, "sink"))
        for pname, p in self.ports.items():
            for b in p["bits"]:
                if not _bit(b):
                    continue
                self.nets.setdefault(b, []).append(("", pname, p["direction"]))


# -----------------------------------------------------------------------------
# the engine
# -----------------------------------------------------------------------------
@dataclass
class Timing:
    period_ns: float = 4.0
    in_slew: float = 0.05        # ns, at primary inputs
    out_load: float = 0.005      # pF, on primary outputs
    clk_slew: float = 0.05       # ns, at flop clock pins (ideal clock)
    # A cell the library does not describe is a macro or a blackbox. Its outputs are
    # registered inside it, so they arrive one clock to out after the edge. There is no
    # memory compiler here, so this number is an assumption and is labelled as one:
    # 0.5 ns is a plausible sky130 1R1W sense amp to tri gate path and it is stated in
    # the report rather than buried.
    macro_clk_to_q: float = 0.5
    macro_pin_cap: float = 0.02  # pF seen on an address pin


class STA:
    def __init__(self, netlist: Netlist, lib: LibertyParser, cfg: Timing) -> None:
        self.nl = netlist
        self.lib = lib
        self.cfg = cfg
        self.arr: Dict[Tuple[int, str], float] = {}
        self.slew: Dict[Tuple[int, str], float] = {}
        self.pred: Dict[Tuple[int, str], Tuple[str, str, str]] = {}

    # --- helpers ---------------------------------------------------------
    def load_of(self, net: int) -> float:
        cap = 0.0
        for cname, pname, _ in self.nl.nets.get(net, []):
            if cname == "":
                cap += self.cfg.out_load
            else:
                cell = self.lib.cells.get(self.nl.cells[cname]["type"])
                if cell is None:
                    cap += self.cfg.macro_pin_cap
                elif pname in cell.pins:
                    cap += float(cell.pins[pname]["cap"])
        return cap

    def _cell(self, cname: str) -> Optional[Cell]:
        return self.lib.cells.get(self.nl.cells[cname]["type"])

    def _conn(self, cname: str, pname: str) -> List[int]:
        return [b for b in self.nl.cells[cname]["connections"].get(pname, []) if _bit(b)]

    # --- propagation ------------------------------------------------------
    def run(self) -> Dict[str, object]:
        cfg, nl = self.cfg, self.nl
        # primary inputs drive at zero arrival with the assumed slew
        for pname, p in nl.ports.items():
            if p["direction"] != "input":
                continue
            for b in p["bits"]:
                if not _bit(b):
                    continue
                for t in ("rise", "fall"):
                    self.arr[(int(b), t)] = 0.0
                    self.slew[(int(b), t)] = cfg.in_slew
                    self.pred[(int(b), t)] = ("", pname, "PI")

        # outputs of cells the liberty does not know: arrive one macro access after
        # the edge, load their input pins with a stated capacitance
        unknown = [c for c, d in nl.cells.items() if self._cell(c) is None]
        if unknown:
            for cname in unknown:
                c = nl.cells[cname]
                for pname, bits in c["connections"].items():
                    for b in bits:
                        if not _bit(b):
                            continue
                        if (b, "rise") not in self.arr:
                            for t in ("rise", "fall"):
                                self.arr[(b, t)] = cfg.macro_clk_to_q
                                self.slew[(b, t)] = cfg.clk_slew
                                self.pred[(b, t)] = (cname, pname, "macro")

        order = self._topo()
        for cname in order:
            cell = self._cell(cname)
            if cell is None:
                continue
            for opin in cell.outputs:
                arcs = cell.arcs.get(opin, [])
                if not arcs:
                    continue
                nets = self._conn(cname, opin)
                for net in nets:
                    load = self.load_of(net)
                    for ot in ("rise", "fall"):
                        best = None
                        for arc in arcs:
                            srcs = self._conn(cname, arc.related_pin)
                            if not srcs:
                                continue
                            it = self._input_transition(arc.sense, ot)
                            a = self.arr.get((srcs[0], it))
                            s = self.slew.get((srcs[0], it))
                            if a is None or s is None:
                                continue
                            tname = "rise" if ot == "rise" else "fall"
                            arr_cell = self._look(cell, arc, tname, s, load)
                            if arr_cell is None:
                                continue
                            tr_cell = self._look(cell, arc, f"{tname}_trans", s, load)
                            cand = a + arr_cell
                            if best is None or cand > best[0]:
                                best = (cand, tr_cell if tr_cell is not None else s,
                                        arc.related_pin, cname)
                        if best is not None:
                            key = (net, ot)
                            if key not in self.arr or best[0] > self.arr[key]:
                                self.arr[key] = best[0]
                                self.slew[key] = best[1]
                                self.pred[key] = (best[3], best[2], "cell")
        return self.report()

    def _input_transition(self, sense: str, out_t: str) -> str:
        if sense == "positive_unate":
            return out_t
        if sense == "negative_unate":
            return "fall" if out_t == "rise" else "rise"
        return out_t                      # non unate: the worst is handled by max

    def _look(self, cell: Cell, arc: Arc, kind: str, slew: float, load: float):
        key = kind if kind in ("rise", "fall", "rise_trans", "fall_trans") else kind
        if kind in ("rise", "fall"):
            tbl = arc.delay.get(kind)
        elif kind == "rise_trans":
            tbl = arc.trans.get("rise")
        else:
            tbl = arc.trans.get("fall")
        if tbl is None:
            return None
        return tbl.at(slew, load)

    def _topo(self) -> List[str]:
        """Kahn's algorithm. A recursive walk blows the stack on a real netlist."""
        net_driver: Dict[int, str] = {}
        for cname, c in self.nl.cells.items():
            cell = self.lib.cells.get(c["type"])
            if cell is None:
                continue
            for opin in cell.outputs:
                for b in c["connections"].get(opin, []):
                    if b is not None and int(b) > 1:
                        net_driver[int(b)] = cname
        deps: Dict[str, set] = {c: set() for c in self.nl.cells}
        users: Dict[str, set] = {c: set() for c in self.nl.cells}
        for cname, c in self.nl.cells.items():
            cell = self.lib.cells.get(c["type"])
            if cell is None:
                continue
            for ipin in cell.inputs:
                for b in c["connections"].get(ipin, []):
                    if _bit(b):
                        d = net_driver.get(b)
                        if d and d != cname and d not in deps[cname]:
                            deps[cname].add(d)
                            users[d].add(cname)
        order: List[str] = [c for c, d in deps.items() if not d]
        head = 0
        while head < len(order):
            c = order[head]
            head += 1
            for u in users[c]:
                deps[u].discard(c)
                if not deps[u]:
                    order.append(u)
        if len(order) != len(self.nl.cells):
            missing = [c for c in self.nl.cells if c not in set(order)]
            order += missing                # combinational loops: do not hang
        return order

    # --- checks -----------------------------------------------------------
    def report(self) -> Dict[str, object]:
        cfg = self.cfg
        T = cfg.period_ns
        worst_setup = None
        worst_hold = None
        worst_where = None
        checked = 0
        for cname, c in self.nl.cells.items():
            cell = self._cell(cname)
            if cell is None or not cell.is_ff or cell.clock_pin is None:
                continue
            for dpin, cons in cell.cons.items():
                srcs = self._conn(cname, dpin)
                if not srcs:
                    continue
                for arc in cons:
                    d_slew = self.slew.get((srcs[0], "rise"), cfg.in_slew)
                    cs = cfg.clk_slew
                    if arc.ctype.startswith("setup"):
                        tbl = arc.delay.get("rise") or arc.delay.get("fall_constraint")
                        if tbl is None:
                            continue
                        setup = tbl.at(d_slew, cs)
                        arr_r = self.arr.get((srcs[0], "rise"), 0.0)
                        arr_f = self.arr.get((srcs[0], "fall"), 0.0)
                        arr = max(arr_r, arr_f)
                        slack = (T - setup) - arr
                        checked += 1
                        if worst_setup is None or slack < worst_setup:
                            worst_setup = slack
                            worst_where = dict(cell=cname, type=cell.name, pin=dpin,
                                               arrival_ns=arr, setup_ns=setup)
                    elif arc.ctype.startswith("hold"):
                        tbl = arc.delay.get("rise") or arc.delay.get("fall_constraint")
                        if tbl is None:
                            continue
                        hold = tbl.at(d_slew, cs)
                        arr_min = min(self.arr.get((srcs[0], "rise"), 0.0),
                                      self.arr.get((srcs[0], "fall"), 0.0))
                        slack = arr_min - hold
                        if worst_hold is None or slack < worst_hold:
                            worst_hold = slack
        tmax = max((v for (n, t), v in self.arr.items()), default=0.0)
        worst_setup = worst_setup if worst_setup is not None else T
        fmax = 1.0 / (T - worst_setup) if (T - worst_setup) > 0 else float("inf")
        return dict(
            cells=len(self.nl.cells), nets=len(self.nl.nets), flops_checked=checked,
            period_ns=T, worst_setup_slack_ns=round(worst_setup, 6),
            worst_hold_slack_ns=None if worst_hold is None else round(worst_hold, 6),
            worst_flop=worst_where, max_arrival_ns=round(tmax, 6),
            fmax_mhz=round(fmax * 1000.0, 1) if fmax != float("inf") else None,
            fmax_ghz=round(fmax, 3) if fmax != float("inf") else None,
            critical_path=self._trace(),
            endpoint=worst_where,
        )

    def _trace(self) -> List[str]:
        if not self.arr:
            return []
        start = max(self.arr, key=lambda k: self.arr[k])
        path = []
        key = start
        seen = 0
        while key in self.pred and seen < 200:
            who, pin, kind = self.pred[key]
            if kind in ("PI", "macro"):
                path.append(f"{kind}:{pin}")
                break
            cell = self._cell(who)
            # find the arc on this input pin so the transition is followed the way the
            # arc's unateness says it should be
            sense = "non_unate"
            for opin, arcs in (cell.arcs.items() if cell else []):
                for arc in arcs:
                    if arc.related_pin == pin:
                        sense = arc.sense
                        break
            srcs = self._conn(who, pin)
            path.append(f"{who.rsplit('$', 1)[-1]}({cell.name.split('__')[-1] if cell else '?'}).{pin}->{key[1]}")
            seen += 1
            if not srcs:
                break
            src = (srcs[0], self._input_transition(sense, key[1]))
            if src not in self.arr:
                break
            key = src
        path = list(reversed(path))[-40:]
        if path:
            path[0] = "START " + path[0]
            path[-1] = path[-1] + " END"
        return path


# -----------------------------------------------------------------------------
# validation, and the command line
# -----------------------------------------------------------------------------
def validate(lib: LibertyParser) -> List[Dict[str, object]]:
    """Three checks that would catch a broken engine, run on the library itself."""
    out: List[Dict[str, object]] = []
    inv = lib.cells.get("sky130_fd_sc_hd__clkinv_1")
    if inv is None:
        return out
    arc = inv.arcs["Y"][0]
    tbl = arc.delay["fall"]
    # 1. a grid point comes back exactly
    want = tbl.values[2][4]
    got = tbl.at(tbl.index_1[2], tbl.index_2[4])
    out.append(dict(check="the library's own table entry is reproduced",
                    ok=abs(got - want) < 1e-9, want=want, got=got))
    # 2. monotone in load and in slew, which any real delay curve is
    d0 = tbl.at(0.05, 0.001)
    d1 = tbl.at(0.05, 0.02)
    s0 = tbl.at(0.01, 0.001)
    s1 = tbl.at(0.5, 0.001)
    out.append(dict(check="delay rises with load", ok=d1 > d0, slow=d0, fast=d1))
    out.append(dict(check="delay rises with input slew", ok=s1 > s0, fast=s0, slow=s1))
    return out


CHAIN_V = """
module invchain (input wire a, output wire y);
  wire n0, n1, n2, n3, n4, n5, n6, n7, n8;
  sky130_fd_sc_hd__clkinv_1 u0 (.A(a),  .Y(n0));
  sky130_fd_sc_hd__clkinv_1 u1 (.A(n0), .Y(n1));
  sky130_fd_sc_hd__clkinv_1 u2 (.A(n1), .Y(n2));
  sky130_fd_sc_hd__clkinv_1 u3 (.A(n2), .Y(n3));
  sky130_fd_sc_hd__clkinv_1 u4 (.A(n3), .Y(n4));
  sky130_fd_sc_hd__clkinv_1 u5 (.A(n4), .Y(n5));
  sky130_fd_sc_hd__clkinv_1 u6 (.A(n5), .Y(n6));
  sky130_fd_sc_hd__clkinv_1 u7 (.A(n6), .Y(n7));
  sky130_fd_sc_hd__clkinv_1 u8 (.A(n7), .Y(n8));
  sky130_fd_sc_hd__clkinv_1 u9 (.A(n8), .Y(y));
endmodule
"""


def validate_chain(lib: LibertyParser) -> List[Dict[str, object]]:
    """Ten inverters, engine against a hand written table loop.

    The expected number is computed here from the library tables directly, without
    using the engine's graph code, so this catches topology and propagation bugs and
    not just interpolation ones.
    """
    import tempfile
    if "sky130_fd_sc_hd__clkinv_1" not in lib.cells:
        return []
    inv = lib.cells["sky130_fd_sc_hd__clkinv_1"]
    arc = inv.arcs["Y"][0]
    cin = float(inv.pins["A"]["cap"])
    cout = 0.005
    out: List[Dict[str, object]] = []

    tmp = tempfile.mkdtemp(prefix="chain_")
    vpath = os.path.join(tmp, "invchain.v")
    open(vpath, "w").write(CHAIN_V)
    read = "; ".join(f"read_verilog -lib {os.path.basename(vpath)}")
    json_out = os.path.join(tmp, "chain.json")
    script = (f"read_verilog {vpath}; hierarchy -top invchain; proc; opt; techmap; opt; "
              f"write_json {json_out}")
    r = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True)
    if not os.path.exists(json_out):
        return out

    nl = Netlist(json_out, top="invchain")
    res = STA(nl, lib, Timing(period_ns=10.0)).run()

    # Hand computation: an inverter is negative unate, so an output rise comes from an
    # input fall and an output fall from an input rise. Both polarities are carried,
    # because a chain's arrival is the later of the two, which is what a timing tool
    # must report when it does not know the launch transition.
    arr = {"rise": 0.0, "fall": 0.0}
    slew = {"rise": 0.05, "fall": 0.05}
    for k in range(10):
        load = cout if k == 9 else cin
        nxt = {}
        nsl = {}
        for t in ("rise", "fall"):
            src = "fall" if t == "rise" else "rise"
            nxt[t] = arr[src] + arc.delay[t].at(slew[src], load)
            nsl[t] = arc.trans[t].at(slew[src], load)
        arr, slew = nxt, nsl
    total = max(arr["rise"], arr["fall"])
    got = res["max_arrival_ns"]
    out.append(dict(check="a ten inverter chain matches a hand computed delay",
                    ok=abs(got - total) < 1e-3, hand=round(total, 6), engine=round(got, 6),
                    note="both polarities carried, load one pin capacitance a stage"))
    return out


def synthesise(top: str, files: List[str], params: Dict[str, int], workdir: str,
               define_synth: bool = False) -> Tuple[Optional[str], str]:
    """Map one design to sky130 and return the path to a Yosys JSON netlist."""
    os.makedirs(workdir, exist_ok=True)
    src = os.path.join(workdir, "src")
    os.makedirs(src, exist_ok=True)
    paths = []
    for f in files:
        target = os.path.join(src, os.path.basename(f))
        shutil_copy(f, target, params)
        paths.append(target)
    json_out = os.path.join(workdir, f"{top}.json")
    read = "; ".join(f"read_verilog {'-DSYNTHESIS ' if define_synth else ''}{p}" for p in paths)
    script = (f"{read}; hierarchy -top {top}; proc; opt; memory -nomap; opt; "
              f"techmap; opt; dfflibmap -liberty {LIBERTY}; "
              f"abc -liberty {LIBERTY}; opt_clean; write_json {json_out}")
    r = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(json_out):
        return None, (r.stderr or r.stdout)[-800:]
    return json_out, ""


def shutil_copy(path: str, dest: str, params: Dict[str, int]) -> None:
    text = open(path).read()
    for k, v in params.items():
        text = re.sub(rf"parameter\s+integer\s+{k}\s*=\s*\d+",
                      f"parameter integer {k} = {v}", text)
    open(dest, "w").write(text)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Liberty driven static timing")
    ap.add_argument("--json", help="a Yosys JSON netlist to analyse")
    ap.add_argument("--design", default="bank_buf_sram",
                    help="bank_buf_sram, dma_ctrl, systolic_array")
    ap.add_argument("--period", type=float, default=4.0, help="clock period, ns")
    ap.add_argument("--out", default="reports/timing.json")
    args = ap.parse_args(argv)

    print("phase 9: static timing, from the Liberty up")
    lib = LibertyParser().parse()
    print(f"  parsed {len(lib.cells)} cells from {os.path.basename(LIBERTY)} "
          f"in {time.time() - lib.t0:.1f} s")
    for row in validate(lib) + validate_chain(lib):
        mark = "ok  " if row["ok"] else "FAIL"
        print(f"  {mark} {row['check']}")
        if not row["ok"]:
            print("        ", row)

    netlist_path = args.json
    if netlist_path is None:
        targets = {
            "bank_buf_sram": (["chip/rtl/sram_1r1w.v", "chip/rtl/bank_buf_sram.v"],
                              {"BANKS": 16, "LINES": 32, "LANES": 8}, True),
            "dma_ctrl": (["chip/rtl/dma_ctrl.v"], {}, False),
            "systolic_array": (["chip/rtl/mac_pe.v", "chip/rtl/systolic_array.v"],
                               {"N": 8}, False),
        }[args.design]
        files = [os.path.join(ROOT, f) for f in targets[0]]
        netlist_path, err = synthesise(args.design, files, targets[1],
                                       os.path.join(ROOT, "build", "sta"),
                                       define_synth=targets[2])
        if netlist_path is None:
            print(f"  synthesis failed: {err}")
            return 1

    nl = Netlist(netlist_path, top=args.design)
    res = STA(nl, lib, Timing(period_ns=args.period)).run()
    res["design"] = args.design
    res["netlist"] = os.path.relpath(netlist_path, ROOT)
    res["liberty"] = os.path.basename(LIBERTY)
    res["tool"] = "this project's Liberty timing pass, not OpenSTA"
    print(f"\n  {args.design}: {res['cells']} cells, {res['flops_checked']} flops checked")
    print(f"  worst setup slack {res['worst_setup_slack_ns']:+.4f} ns "
          f"at {args.period:.3f} ns")
    if res.get("fmax_ghz"):
        print(f"  highest clock with positive slack {res['fmax_ghz']:.3f} GHz "
              f"({res['fmax_mhz']:.0f} MHz)")
    print(f"  max arrival {res['max_arrival_ns']:.4f} ns")
    if res["critical_path"]:
        print("  critical path: " + " <- ".join(res["critical_path"][-8:]))
    out = os.path.join(ROOT, args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(res, open(out, "w"), indent=1)
    print(f"  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
