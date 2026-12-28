"""The claim ledger: every published number, tied to the artifact that produced it.

This is the part of Genesis that is a product rather than a research demo. A design
search that says "1.8x faster" is worth very little to the person signing the tape-out,
because there is no way to tell a measurement from a model, a fresh result from a stale
one, or an honest run from an edited JSON file. A search that hands over a bundle which
*re-derives* every number from the tool output, names the tool version, the library hash
and the bench hash, and fails loudly when any of them move, is worth a great deal.

So the rule in this file: **claims are re-derived, never trusted.** The bundle stores
hashes and provenance. When it is verified, the numbers are parsed out of the logs again
and compared against what the bundle asserts. Editing a number in a bundle breaks
verification, because the log is the source and the bundle is only a summary of it.
Editing the log as well breaks the log's hash, which is inside the bundle's own digest.

The residual gap is stated rather than papered over: an adversary who edits the log, then
the hash, then re-signs the whole bundle can produce a consistent forgery. `--rerun`
closes that by rebuilding the design and re-simulating it from the description, which is
what a third party should do before believing anything that matters.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from typing import Dict, List, Optional, Tuple

from genesis import emit as emit_mod
from genesis import lab
from genesis.schema import ArchSpec

BUNDLES = os.path.join(lab.ROOT, "reports", "genesis", "bundles")

# artifacts a claim can rest on, and what each one proves
ARTIFACTS = {
    "spec.json": "the architecture description the candidate was built from",
    "pe.sv": "the emitted processing element",
    "array.sv": "the emitted compute array",
    "shim.sv": "the generated design under the hand written module name",
    "sim.log": "the unmodified Generation 0 bench's output for this design",
    "synth.log": "the mapper's output for this design",
    "netlist.v": "the mapped netlist",
}


def sha256_file(path: str) -> Optional[str]:
    if not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _first_line(cmd: List[str]) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=lab.env(), timeout=60)
        return ((r.stdout or "") + (r.stderr or "")).strip().splitlines()[0][:120]
    except Exception as e:  # pragma: no cover - tool missing is not a test failure
        return f"unavailable ({e.__class__.__name__})"


def environment() -> Dict[str, object]:
    """What produced the numbers: tool versions and every input that could move them."""
    lib = lab.liberty()
    return {
        "simulator": _first_line(["iverilog", "-V"]),
        "synthesis": _first_line(["yosys", "-V"]),
        "python": _first_line(["python3", "--version"]),
        "race": os.path.basename(lib) if lib else None,
        "library_sha256": sha256_file(lib) if lib else None,
        "dont_use_sha256": sha256_file(lab.DONT_USE),
        "bench_sha256": sha256_file(lab.BENCH),
        "bench": os.path.relpath(lab.BENCH, lab.ROOT),
        "synth_script_sha256": sha256_file(lab.SYNTH_TCL),
    }


# ------------------------------------------------------------- claim extraction
def claims_from_logs(outdir: str) -> Dict[str, Optional[float]]:
    """Re-derive every claim from the logs. Nothing here reads the record."""
    out: Dict[str, Optional[float]] = {}
    sim_path = os.path.join(outdir, "sim.log")
    syn_path = os.path.join(outdir, "synth.log")
    sim = open(sim_path).read() if os.path.isfile(sim_path) else ""
    syn = open(syn_path).read() if os.path.isfile(syn_path) else ""

    m = re.search(r"tiles (\d+), accumulators checked (\d+), MACs exercised (\d+)", sim)
    out["tiles"] = float(m.group(1)) if m else None
    out["accumulators_checked"] = float(m.group(2)) if m else None
    out["macs_exercised"] = float(m.group(3)) if m else None
    out["mismatches"] = 0.0 if "RESULT: PASS" in sim else (
        float(re.search(r"RESULT: FAIL \((\d+) mismatches\)", sim).group(1))
        if re.search(r"RESULT: FAIL \((\d+) mismatches\)", sim) else None)
    # no log means unknown, not zero: a candidate that was never simulated must not read as
    # a candidate that failed, or every unsigned candidate looks like evidence of a failure
    out["bench_passed"] = (1.0 if "RESULT: PASS" in sim
                           else 0.0 if "RESULT: FAIL" in sim else None)

    a = re.search(r"Chip area for module '\\\\?systolic_array':\s*([0-9.]+)", syn)
    out["area_um2"] = float(a.group(1)) if a else None
    counts = re.findall(r"^\s*(\d+)\s+[0-9.E+]+\s+(sky130_\S+)$", syn, re.M)
    out["cells"] = float(sum(int(n) for n, _ in counts)) if counts else None
    out["flops"] = float(sum(int(n) for n, name in counts if re.search(r"__df", name))) \
        if counts else None
    return out


CLAIM_TIERS = {
    "tiles": ("rtl_sim", "chip/tb/tb_systolic_array.v"),
    "accumulators_checked": ("rtl_sim", "chip/tb/tb_systolic_array.v"),
    "macs_exercised": ("rtl_sim", "chip/tb/tb_systolic_array.v"),
    "mismatches": ("rtl_sim", "chip/tb/tb_systolic_array.v"),
    "bench_passed": ("rtl_sim", "chip/tb/tb_systolic_array.v"),
    "area_um2": ("synth", "physical/synth.tcl + standard cell liberty"),
    "cells": ("synth", "physical/synth.tcl + standard cell liberty"),
    "flops": ("synth", "physical/synth.tcl + standard cell liberty"),
}


# --------------------------------------------------------------------- bundling
class NothingToSign(Exception):
    """A bundle needs artifacts. A record on its own is a claim, not evidence."""


def build_bundle(digest: str) -> Dict[str, object]:
    """Assemble the evidence for one candidate and sign it."""
    outdir = os.path.join(lab.BUILD, digest)
    record_path = os.path.join(lab.RECORDS, digest + ".json")
    if not os.path.isdir(outdir) or not os.path.isfile(record_path):
        raise FileNotFoundError(f"no build or record for candidate {digest}")
    record = json.load(open(record_path))
    spec = ArchSpec.from_dict(dict(
        name=record["candidate"], generation=record["generation"],
        parents=tuple(record.get("parents", [])), mutation=record["mutation"],
        fabric=record["arch"]))

    artifacts = {}
    for name, why in ARTIFACTS.items():
        path = os.path.join(outdir, name)
        artifacts[name] = {"sha256": sha256_file(path), "why": why,
                           "present": os.path.isfile(path)}
    # A candidate decided by a generated bench carries that bench as an artifact. It is the
    # thing that decided it, so it belongs in the evidence: a "pass" whose bench is not in
    # the bundle is a pass nobody can re-derive.
    gen_bench = os.path.join(outdir, "bench_gen.sv")
    if os.path.isfile(gen_bench):
        artifacts["bench_gen.sv"] = {
            "sha256": sha256_file(gen_bench), "present": True,
            "why": "the generated bench for this candidate's port contract: the thing that "
                   "decided it, so it is part of the claim"}

    claims = claims_from_logs(outdir)
    # A bundle signed where nothing was measured is a signature over an empty claim list:
    # it verifies forever and proves nothing. Refuse it instead, so "the bundle exists" can
    # only ever mean "the artifacts were on the machine that signed it".
    if not any(v is not None for v in claims.values()):
        raise NothingToSign(
            f"{digest}: no bench or mapper output in {os.path.relpath(outdir, lab.ROOT)}. "
            f"A bundle is signed over artifacts, not over a record, so there is nothing to "
            f"sign here — run the candidate on a machine with the tools.")
    claim_rows = []
    for key, value in claims.items():
        tier, source = CLAIM_TIERS.get(key, ("rtl_sim", "unknown"))
        claim_rows.append({
            "claim": key, "value": value, "tier": tier, "produced_by": source,
            "derived_from": "sim.log" if tier == "rtl_sim" else "synth.log",
        })

    bundle = {
        "format": "tessera-genesis-bundle/1",
        "candidate": record["candidate"],
        "digest": digest,
        "structure_digest": spec.digest(),
        "spec": json.loads(spec.to_json()),
        "mutation": record["mutation"],
        "parents": record.get("parents", []),
        "environment": environment(),
        "artifacts": artifacts,
        "claims": claim_rows,
        "declared": {"latency_at_spec_n": record["verify"].get("latency_at_spec_n"),
                     "latency_rule": record["verify"].get("latency_rule")},
        "note": "claims are re-derived from the artifacts at verification time; this file "
                "is a summary and a signature, not the source",
    }
    body = json.dumps({k: v for k, v in bundle.items() if k != "signature"},
                      sort_keys=True, separators=(",", ":"))
    bundle["signature"] = hashlib.sha256(body.encode()).hexdigest()
    return bundle


def write_bundle(digest: str) -> str:
    os.makedirs(BUNDLES, exist_ok=True)
    b = build_bundle(digest)
    path = os.path.join(BUNDLES, f"{digest}.json")
    with open(path, "w") as fh:
        json.dump(b, fh, indent=1, sort_keys=True)
    return path


# ------------------------------------------------------------------ verification
def verify_bundle(path: str, rerun: bool = False) -> Tuple[bool, List[str], Dict[str, object]]:
    """Re-derive every claim and every hash; report each problem it finds."""
    problems: List[str] = []
    bundle = json.load(open(path))
    digest = bundle["digest"]
    outdir = os.path.join(lab.BUILD, digest)

    # 1. the signature covers the whole body
    body = json.dumps({k: v for k, v in bundle.items() if k != "signature"},
                      sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(body.encode()).hexdigest() != bundle.get("signature"):
        problems.append("signature does not match the body: the bundle was edited")

    # 2. artifacts still hash to what the bundle says. The RTL and the description are
    #    re-derived from the description in the bundle, not read off the disk: a leftover
    #    file in build/ that happens to match proves nothing about the emitter, and a
    #    candidate whose generator has since changed is exactly the case the ledger exists
    #    to catch. Tool output (logs) cannot be re-derived without running the tool, so it
    #    is hashed where it sits and only re-derived under --rerun.
    spec = None
    if bundle.get("spec"):
        try:
            spec = ArchSpec.from_json(json.dumps(bundle["spec"]))
        except Exception as exc:                        # a bundle naming an unknown structure
            problems.append(f"spec: the description in the bundle will not load ({exc})")
    fresh = {}
    if spec is not None:
        fresh = dict(emit_mod.emit(spec))
        fresh["spec.json"] = spec.to_json()
    for name, info in bundle["artifacts"].items():
        if name in fresh:
            actual = hashlib.sha256(fresh[name].encode()).hexdigest()
            if actual != info.get("sha256"):
                problems.append(f"{name}: re-derived hash {actual[:12]} != recorded "
                                f"{str(info.get('sha256'))[:12]} "
                                f"(the emitter no longer produces the artefacts that were signed)")
        else:
            actual = sha256_file(os.path.join(outdir, name))
            if actual != info.get("sha256"):
                problems.append(f"{name}: hash {str(actual)[:12]} != recorded "
                                f"{str(info.get('sha256'))[:12]}")

    # 3. environment: the bench and the library are part of the claim, not context
    env_now = environment()
    for key in ("bench_sha256", "library_sha256", "dont_use_sha256", "synth_script_sha256"):
        if env_now.get(key) != bundle["environment"].get(key):
            problems.append(f"{key}: changed since the bundle was signed "
                            f"(that invalidates the claim, not just the setup)")

    # 4. the numbers are re-derived from the logs, not read from the bundle
    derived = claims_from_logs(outdir)
    for row in bundle["claims"]:
        got = derived.get(row["claim"])
        if got != row["value"]:
            problems.append(f"claim {row['claim']}: bundle says {row['value']}, "
                            f"artifacts say {got}")

    # 5. optional: rebuild from the description and re-simulate
    if rerun:
        spec = ArchSpec.from_json(json.dumps(bundle["spec"]))
        rec = lab.evaluate(spec, synth=False)
        if rec["verify"].get("mismatches") != 0:
            problems.append(f"rerun: the description no longer passes the bench "
                            f"({rec['verify'].get('mismatches')} mismatches)")
        elif derived.get("tiles") and rec["verify"].get("tiles") != derived.get("tiles"):
            problems.append("rerun: simulated a different number of tiles")

    return (not problems), problems, bundle


def summary(bundle: Dict[str, object]) -> str:
    c = {r["claim"]: r["value"] for r in bundle["claims"]}
    return (f"{bundle['candidate']:28s} bench {'PASS' if c.get('bench_passed') else 'FAIL'}"
            f"  tiles {c.get('tiles')}  mismatches {c.get('mismatches')}"
            f"  cells {c.get('cells')}  area {c.get('area_um2')} um2"
            f"  [{bundle['signature'][:12]}]")
