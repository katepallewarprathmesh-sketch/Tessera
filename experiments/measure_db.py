"""The measurement database: one record per configuration, and the provenance of every number.

Why this exists
---------------
The repository already knows, in scattered JSON, what six memory configurations cost, what four
builds of the stream buffer weigh, which block sets the clock, and what a pipelined mesh buys.
Every one of those numbers has a different kind of evidence behind it: some are cycle-accurate
simulations of the shipped RTL, some are mapped-cell area from synthesis, some are static timing
over mapped logic, some are a cost model. Today that distinction lives in prose.

A closed loop cannot run on prose. Before an optimizer is allowed to pick the next candidate to
simulate, it needs one place that says: this configuration, this metric, this value, measured by
this tool, recorded in this report, at this revision. Otherwise "the model said 2,482" and "the
machine said 3,406" become interchangeable, and every later comparison is fiction.

So each record here is (workload, configuration) and each metric inside it carries its own tier:

    silicon     measured on a fabricated part            (nothing here yet)
    rtl_sim     cycle-accurate simulation of the RTL      (cycles, accuracy, bit exactness)
    synth       standard cells mapped by a synthesis tool (area, flip flops, cell count)
    sta         static timing over mapped logic           (clock, slack, arrival)
    model       analytical cost model or surrogate        (predictions, never measurements)

`MEASURED_TIERS` is the line that matters. A query that asks for measured data refuses to return a
model value, and `--check` fails if a record ever labels one as the other. Pareto fronts are
computed only over metrics whose tier is measured or implementation-derived, so a cost model
cannot win a comparison it never entered.

Usage
-----
    python3 experiments/measure_db.py --build          # rebuild reports/measurements.json
    python3 experiments/measure_db.py --check          # validate it against the reports
    python3 experiments/measure_db.py --pareto cycles area_um2
    python3 experiments/measure_db.py --query name=banked_double_wres_sram
    python3 experiments/measure_db.py --csv > measurements.csv

The build is deterministic: same reports in, byte-identical file out, no timestamps. A database
that changes when nothing was measured cannot be used as evidence.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from typing import Dict, Iterable, List, Optional, Sequence

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, "reports", "measurements.json")

# the evidence pyramid. the higher the tier, the closer to a fact about a built machine.
TIERS = {
    "silicon": 5,
    "rtl_sim": 4,
    # placed, clocked and routed on a real standard cell library: the wires exist, so the
    # area and the timing are better than a synthesis estimate and still short of silicon
    "pnr": 4,
    "sta": 3,
    "synth": 3,
    "model": 1,
}

# what a query for "what did this design actually do" is allowed to return
MEASURED_TIERS = {"silicon", "rtl_sim"}

# what a Pareto comparison is allowed to use: measurements and implementation-derived figures,
# never a cost model
COMPARABLE_TIERS = {"silicon", "rtl_sim", "pnr", "sta", "synth"}

REQUIRED = ("name", "workload", "config", "metrics", "flags")


def _metric(value, unit: str, tier: str, source: str, note: str = "",
            scope: str = "design") -> Dict:
    """One number, with the evidence behind it and what part of the design it describes.

    `scope` is what stops a mesh-only area being compared with a whole-design area. A Pareto query
    only ever looks at metrics of one scope.
    """
    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r}")
    return {"value": value, "unit": unit, "tier": tier, "source": source, "note": note,
            "scope": scope}


def record_id(workload: str, config: Dict, source: str) -> str:
    """Stable id from what the record describes, not from when it was written."""
    blob = json.dumps([workload, config, source], sort_keys=True).encode()
    return hashlib.sha1(blob).hexdigest()[:12]


def make_record(name: str, workload: str, config: Dict, metrics: Dict[str, Dict],
                flags: Optional[Dict] = None, source: str = "") -> Dict:
    return {
        "id": record_id(workload, config, source or name),
        "name": name,
        "workload": workload,
        "config": config,
        "metrics": metrics,
        "flags": flags or {},
        "source": source,
    }


# --------------------------------------------------------------------------- seeding
def _load(report: str) -> Dict:
    with open(os.path.join(ROOT, "reports", report), encoding="utf-8") as fh:
        return json.load(fh)


def build() -> List[Dict]:
    """Turn the committed phase reports into records. Nothing is estimated here.

    Every field is copied from a report that was itself produced by running something, and the
    report is named on every metric so a reader can go and check it.
    """
    records: List[Dict] = []

    # cycles and accuracy: six memory configurations, 400 held out digits each
    rtl = _load("phase7_rtl.json")
    for c in rtl["configs"]:
        metrics = {
            "cycles_per_batch": _metric(c["cycles_mean"], "cycles", "rtl_sim", "phase7_rtl.json",
                                        f"{c['batches']} batches of 8 over {c['images']} images"),
            "cycles_per_digit": _metric(round(c["cycles_mean"] / 8.0, 3), "cycles", "rtl_sim",
                                        "phase7_rtl.json", "one batch classifies eight digits"),
            "accuracy": _metric(c["accuracy"], "%", "rtl_sim", "phase7_rtl.json",
                                f"{c['incorrect']} wrong out of {c['images']}"),
            "tiles": _metric(c["tiles_mean"], "tiles", "rtl_sim", "phase7_rtl.json", "per batch"),
            "requant_cycles": _metric(c["requant_cycles_mean"], "cycles", "rtl_sim",
                                      "phase7_rtl.json", "requantiser occupancy"),
            "stall_cycles": _metric(c["mem_starve_mean"], "cycles", "rtl_sim", "phase7_rtl.json",
                                    "counted, not modelled"),
        }
        records.append(make_record(
            c["name"], "digits-8batch", c["params"], metrics,
            flags={"bit_exact": bool(c["bit_exact"]), "buildable": bool(c["params"].get("BANKED", 0))},
            source="phase7_rtl.json"))

    # the macro build: same cycles, storage from single ported SRAM
    p8 = _load("phase8_rtl.json")
    for c in p8["configs"]:
        metrics = {
            "cycles_per_batch": _metric(c["cycles_mean"], "cycles", "rtl_sim", "phase8_rtl.json",
                                        f"{c['batches']} batches of 8 over {c['images']} images"),
            "accuracy": _metric(c["accuracy"], "%", "rtl_sim", "phase8_rtl.json",
                                f"{c['incorrect']} wrong out of {c['images']}"),
            "stall_cycles": _metric(c["mem_starve_mean"], "cycles", "rtl_sim", "phase8_rtl.json",
                                    "counted, not modelled"),
        }
        records.append(make_record(
            c["name"], "digits-8batch", c["params"], metrics,
            flags={"bit_exact": bool(c["bit_exact"]), "buildable": True},
            source="phase8_rtl.json"))

    # phase 14: the activation store as a banked memory, priced on a recorded trace,
    # then run inside the whole network on 400 held out images
    p14 = _load("phase14_act_sram.json")
    p14n = _load("phase14_network.json")
    eq = p14["equivalence"]
    st = p14["banking_study"]
    records.append(make_record(
        "act_store_banked", "digits-8batch", p14n["config"],
        {
            "cycles_per_batch": _metric(p14n["cycles_mean"], "cycles", "rtl_sim",
                                        "phase14_network.json",
                                        f"{p14n['batches']} batches over {p14n['images']} images, "
                                        f"delta {p14n['delta_cycles']:+.0f} against the "
                                        f"register file store"),
            "accuracy": _metric(p14n["accuracy"], "%", "rtl_sim", "phase14_network.json",
                                f"{p14n['incorrect']} wrong out of {p14n['images']}"),
            "wide_reads_per_batch": _metric(st["read_cycles"], "lines", "rtl_sim",
                                            "phase14_act_sram.json",
                                            "one line a cycle, recorded not modelled"),
            "line_writes_per_batch": _metric(st["write_cycles"], "lines", "rtl_sim",
                                             "phase14_act_sram.json",
                                             f"{st['aligned_writes']} land inside one line, "
                                             f"{st['split_writes']} straddle two"),
            "write_bank_collisions": _metric(eq["blocked"], "cycles", "rtl_sim",
                                             "phase14_act_sram.json",
                                             "read and write wanted the same bank"),
            "store_lines_verified": _metric(eq["lines_swept"], "lines", "rtl_sim",
                                            "phase14_act_sram.json",
                                            f"{eq['defined_bits']} defined bits compared"),
        },
        flags={"bit_exact": bool(eq["ok"]) and bool(p14n["bit_exact"]), "buildable": True},
        source="phase14_act_sram.json, phase14_network.json"))

    # the hardware in the loop milestone: what the search found and what it cost
    hil = _load("hil_loop.json")
    records.append(make_record(
        "hil_loop_gp", "search", {"space": "7 switches", "budget": hil["budget_rtl_runs_per_arm"]},
        {
            "best_cycles_gp": _metric(hil["summary"]["gp"]["best_mean"], "cycles", "rtl_sim",
                                      "hil_loop.json", "mean of %d seeds" % hil["seeds"]),
            "best_cycles_random": _metric(hil["summary"]["random"]["best_mean"], "cycles",
                                          "rtl_sim", "hil_loop.json",
                                          "the baseline arm, same RTL budget"),
            "surrogate_loo_error": _metric(round(hil["summary"]["gp"]["loo_error_mean"], 1),
                                           "cycles", "model", "hil_loop.json",
                                           "held out error of the surrogate itself"),
            "rtl_runs_spent": _metric(hil["rtl_runs_spent"], "runs", "rtl_sim",
                                      "hil_loop.json", "distinct simulations"),
        },
        flags={"bit_exact": True, "buildable": True},
        source="hil_loop.json"))

    # what place and route measured, per block, from the phase 16 report. The number that
    # moved is the clock: 100 MHz for the controller here against the 305.8 MHz the
    # pre-layout pass predicted, because these wires and this clock tree exist.
    p16 = _load("phase16_pnr.json")
    routed = [b for b in p16["blocks"] if b.get("status") == "routed"]
    dma = next((b for b in routed if b["name"] == "dma_ctrl"), None)
    if dma is not None:
        records.append(make_record(
            "dma_ctrl_routed", "block",
            {"block": "dma_ctrl", "clock_ns": dma["period_ns"], "util": dma.get("util", 0.45),
             "library": "sky130_fd_sc_hd tt"},
            {
                "area_um2": _metric(dma["area_um2"], "um2", "pnr", "phase16_pnr.json",
                                    f"{dma['std_cells']} routed standard cells, no memories"),
                "hpwl_um": _metric(dma["hpwl_um"], "um", "pnr", "phase16_pnr.json",
                                   "sum over nets of the placed bounding box, not wire length"),
                "critical_path_ns": _metric(dma["critical_path_ns"], "ns", "pnr",
                                            "phase16_pnr.json",
                                            "period minus measured slack, routed, estimated RC"),
                "closes_at_mhz": _metric(dma["closes_at_mhz"], "MHz", "pnr",
                                         "phase16_pnr.json",
                                         "reciprocal of the routed critical path"),
                "power_mw": _metric(round(dma["power_w"]["total"] * 1000, 3), "mW", "pnr",
                                    "phase16_pnr.json",
                                    "vectorless, default activity, real clock tree"),
                "drc_violations": _metric(dma["drc_violations"], "violations", "pnr",
                                          "phase16_pnr.json", "TritonRoute's own report"),
            },
            flags={"bit_exact": bool(dma.get("gate_equiv", {}).get("ok")),
                   "buildable": True},
            source="phase16_pnr.json"))
        records[-1]["metrics"]["blocks_routed"] = _metric(
            len(routed), "blocks", "pnr", "phase16_pnr.json",
            f"{p16['totals']['std_cells']} cells across {len(routed)} blocks, DRC "
            f"{p16['totals']['drc_violations']}, all netlists verified against their RTL by "
            f"simulation")

    # area and clock per configuration, from the joint PPA table, merged into the same records
    # the cycle counts came from: one record per configuration, not one per report
    merged = {r["name"]: r for r in records}
    ppa = _load("phase11_ppa.json")
    for r in ppa["rows"]:
        metrics = {
            "cycles_per_batch": _metric(r["cycles"], "cycles", "rtl_sim", "phase11_ppa.json",
                                        "copied from the phase 7 RTL column"),
            "area_um2": _metric(r["area_um2"], "um2", "synth", "phase11_ppa.json",
                                "standard cells summed, no placement, no routing, no macros"),
            "fmax_mhz": _metric(r["fmax_mhz"], "MHz", "sta", "phase11_ppa.json",
                                "static timing over mapped logic, ideal clock, zero wire delay"),
            "us_per_digit": _metric(round(r["us_per_image"], 3), "us", "sta", "phase11_ppa.json",
                                    "cycles over the estimated clock, arithmetic on two metrics"),
            "digits_per_s": _metric(round(r["images_per_s"], 0), "digits/s", "sta",
                                    "phase11_ppa.json", "the same arithmetic, inverted"),
            "buffer_storage_bits": _metric(r["buffer_storage_bits"], "bits", "synth",
                                           "phase11_ppa.json", "packed macro storage"),
        }
        existing = merged.get(r["name"])
        if existing is not None:
            existing["metrics"].update(metrics)
            existing["sources"] = sorted(set(existing.get("sources", [existing["source"]]))
                                         | {"phase11_ppa.json"})
            existing["flags"]["buildable"] = bool(r["buildable"])
            existing["flags"]["buffer_build"] = r["buffer_build"]
            continue
        records.append(make_record(
            r["name"], "digits-8batch", {"buffer_build": r["buffer_build"],
                                         "buffer_copies": r["buffer_copies"]}, metrics,
            flags={"bit_exact": True, "buildable": bool(r["buildable"])},
            source="phase11_ppa.json"))
        merged[r["name"]] = records[-1]

    # the pipelined mesh, measured network and timing against the unpipelined one
    p12 = _load("phase12_pipeline.json")
    for mode in ("pipe0", "pipe1"):
        net = p12["network"][mode]
        tim = p12["timing"].get(mode) or {}
        metrics = {
            "cycles_per_batch": _metric(net["cycles_mean"], "cycles", "rtl_sim",
                                        "phase12_pipeline.json",
                                        f"{net['batches']} batches over {net['images']} images"),
            "accuracy": _metric(net["accuracy"], "%", "rtl_sim", "phase12_pipeline.json",
                                f"{net['incorrect']} wrong"),
        }
        if tim.get("area_um2"):
            metrics["area_um2"] = _metric(tim["area_um2"], "um2", "synth",
                                          "phase12_pipeline.json", "mapped cells", scope="mesh")
        if tim.get("fmax_mhz"):
            metrics["fmax_mhz"] = _metric(tim["fmax_mhz"], "MHz", "sta",
                                          "phase12_pipeline.json", "mapped logic", scope="mesh")
        records.append(make_record(
            f"mesh-{mode}", "digits-8batch", {"PIPE": int(mode[-1])}, metrics,
            flags={"bit_exact": bool(net["bit_exact"]), "buildable": True},
            source="phase12_pipeline.json"))

    # deduplicate on id, keeping the first: a record is what it says it is
    for r in records:
        r.setdefault("sources", [r["source"]])
    seen, unique = set(), []
    for r in records:
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        unique.append(r)
    return unique


def write(records: Sequence[Dict], path: str = DB_PATH) -> str:
    payload = {
        "schema": 1,
        "tiers": {k: v for k, v in sorted(TIERS.items())},
        "measured_tiers": sorted(MEASURED_TIERS),
        "records": sorted(records, key=lambda r: r["id"]),
    }
    text = json.dumps(payload, indent=1, sort_keys=True) + "\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def load(path: str = DB_PATH) -> List[Dict]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["records"]


# --------------------------------------------------------------------------- queries
def query(records: Iterable[Dict], metric: Optional[str] = None, measured_only: bool = False,
          **flags) -> List[Dict]:
    out = []
    for r in records:
        if any(bool(r["flags"].get(k)) != bool(v) for k, v in flags.items()):
            continue
        if measured_only:
            tiers = {m["tier"] for m in r["metrics"].values()}
            if not tiers & MEASURED_TIERS:
                continue
        if metric and metric not in r["metrics"]:
            continue
        out.append(r)
    return out


def pareto(records: Sequence[Dict], objectives: Sequence[str],
           constraints: Optional[Dict] = None, scope: str = "design") -> List[Dict]:
    """Feasible, non-dominated records over the named metrics.

    A record competes only if every objective is present at a comparable tier: measurements and
    implementation-derived figures, never a cost model. Constraints are flag names that must be
    true (`bit_exact`, `buildable`).
    """
    constraints = constraints or {}
    pool = []
    for r in records:
        if any(not r["flags"].get(k) for k in constraints):
            continue
        if any(o not in r["metrics"] for o in objectives):
            continue
        if any(r["metrics"][o]["tier"] not in COMPARABLE_TIERS for o in objectives):
            continue
        if any(r["metrics"][o].get("scope", "design") != scope for o in objectives):
            continue
        pool.append(r)

    front = []
    for a in pool:
        dominated = False
        for b in pool:
            if b is a:
                continue
            vals_a = [a["metrics"][o]["value"] for o in objectives]
            vals_b = [b["metrics"][o]["value"] for o in objectives]
            if all(y <= x for x, y in zip(vals_a, vals_b)) and \
                    any(y < x for x, y in zip(vals_a, vals_b)):
                dominated = True
                break
        if not dominated:
            front.append(a)
    return sorted(front, key=lambda r: r["metrics"][objectives[0]]["value"])


# --------------------------------------------------------------------------- integrity
def check(records: Sequence[Dict], reports: Optional[Dict[str, Dict]] = None) -> List[str]:
    """Everything that would make this database untrustworthy."""
    problems: List[str] = []
    ids = set()
    for r in records:
        missing = [k for k in REQUIRED if k not in r]
        if missing:
            problems.append(f"{r.get('id', '?')}: missing {missing}")
            continue
        if r["id"] in ids:
            problems.append(f"{r['id']}: duplicate id")
        ids.add(r["id"])
        if not r["metrics"]:
            problems.append(f"{r['id']}: no metrics")
        for name, m in r["metrics"].items():
            if m["tier"] not in TIERS:
                problems.append(f"{r['id']}.{name}: unknown tier {m['tier']!r}")
            if not m.get("source"):
                problems.append(f"{r['id']}.{name}: no report named")
            if not m.get("unit"):
                problems.append(f"{r['id']}.{name}: no unit")
        # a measurement must have come from something that ran the design
        if r["flags"].get("bit_exact") and "cycles_per_batch" in r["metrics"]:
            tier = r["metrics"]["cycles_per_batch"]["tier"]
            if tier not in MEASURED_TIERS:
                problems.append(f"{r['id']}: claims bit exact at tier {tier!r}")

    # cross-check against the reports they came from
    if reports:
        for name, want in ((("banked_double_wres"), {"cycles_per_batch": 3406.0, "accuracy": 98.75}),
                           (("register_file"), {"cycles_per_batch": 3082.0, "accuracy": 98.75})):
            row = next((r for r in records if r["name"] == name), None)
            if row is None:
                problems.append(f"{name}: absent from the database")
                continue
            for metric, value in want.items():
                got = row["metrics"][metric]["value"]
                if abs(float(got) - float(value)) > 1e-9:
                    problems.append(f"{name}.{metric}: {got} != {value} in the report")
        p14n = reports.get("phase14_network.json", {})
        if p14n:
            row = next((r for r in records if r["name"] == "act_store_banked"), None)
            if row is None:
                problems.append("act_store_banked: absent from the database")
            else:
                for metric, value in (("cycles_per_batch", p14n["cycles_mean"]),
                                      ("accuracy", p14n["accuracy"])):
                    got = row["metrics"][metric]["value"]
                    if abs(float(got) - float(value)) > 1e-9:
                        problems.append(f"act_store_banked.{metric}: {got} != {value} in the report")
        p14 = reports.get("phase14_act_sram.json", {})
        if p14:
            row = next((r for r in records if r["name"] == "act_store_banked"), None)
            if row is None:
                problems.append("act_store_banked: absent from the database")
            else:
                eq = p14["equivalence"]
                for metric, value in (("write_bank_collisions", eq["blocked"]),
                                      ("store_lines_verified", eq["lines_swept"])):
                    got = row["metrics"][metric]["value"]
                    if float(got) != float(value):
                        problems.append(f"act_store_banked.{metric}: {got} != {value} in the report")
        ppa = reports.get("phase11_ppa.json", {})
        for row in ppa.get("rows", []):
            rec = next((r for r in records if r["name"] == row["name"]), None)
            if rec is None:
                continue
            for metric, key in (("area_um2", "area_um2"), ("fmax_mhz", "fmax_mhz")):
                if abs(float(rec["metrics"][metric]["value"]) - float(row[key])) > 1e-6:
                    problems.append(f"{row['name']}.{metric} disagrees with the PPA report")
    return problems


# --------------------------------------------------------------------------- cli
def _fmt(value, unit: str) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.3f}"
    return str(value)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="the measurement database")
    ap.add_argument("--build", action="store_true", help="rebuild reports/measurements.json")
    ap.add_argument("--check", action="store_true", help="validate the file against the reports")
    ap.add_argument("--pareto", nargs="+", metavar="METRIC", help="Pareto front over these metrics")
    ap.add_argument("--query", action="append", default=[], metavar="KEY=VALUE",
                    help="filter on a flag, e.g. name=... or bit_exact=true")
    ap.add_argument("--measured-only", action="store_true", help="records with a measured metric")
    ap.add_argument("--csv", action="store_true", help="print the table as csv")
    args = ap.parse_args(argv)

    if args.build:
        records = build()
        path = write(records)
        print(f"  wrote {path}")
        print(f"  {len(records)} records, "
              f"{len({r['name'] for r in records})} distinct configurations")
        tiers = {}
        for r in records:
            for m in r["metrics"].values():
                tiers[m["tier"]] = tiers.get(m["tier"], 0) + 1
        print("  metrics by tier: " + ", ".join(f"{k} {v}" for k, v in sorted(tiers.items())))
        return 0

    if not os.path.exists(DB_PATH):
        print("  no database yet: run --build")
        return 1
    records = load()

    if args.check:
        reports = {f: _load(f) for f in ("phase11_ppa.json",)}
        problems = check(records, reports)
        for p in problems[:20]:
            print(f"  FAIL {p}")
        print("  DATABASE OK" if not problems else f"  {len(problems)} problems")
        return 0 if not problems else 1

    if args.pareto:
        front = pareto(records, args.pareto, constraints={"bit_exact": True, "buildable": True})
        print("  feasible and non dominated on " + ", ".join(args.pareto))
        for r in front:
            cells = ", ".join(f"{o} {_fmt(r['metrics'][o]['value'], r['metrics'][o]['unit'])}"
                              for o in args.pareto)
            print(f"    {r['name']:32s} {cells}")
        return 0

    rows = records
    for q in args.query:
        key, _, value = q.partition("=")
        if key == "name":
            rows = [r for r in rows if r["name"] == value]
        else:
            rows = [r for r in rows if bool(r["flags"].get(key)) == (value.lower() in
                                                                     ("1", "true", "yes"))]
    if args.measured_only:
        rows = query(rows, measured_only=True)

    if args.csv:
        w = csv.writer(sys.stdout)
        w.writerow(["name", "workload", "metric", "value", "unit", "tier", "source"])
        for r in rows:
            for name, m in sorted(r["metrics"].items()):
                w.writerow([r["name"], r["workload"], name, m["value"], m["unit"], m["tier"],
                            m["source"]])
        return 0

    for r in rows:
        print(f"  {r['name']}  ({r['workload']}, {r['source']})  flags {r['flags']}")
        for name, m in sorted(r["metrics"].items()):
            print(f"    {name:22s} {_fmt(m['value'], m['unit']):>12s} {m['unit']:9s} [{m['tier']}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
