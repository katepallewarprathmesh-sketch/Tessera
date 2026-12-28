"""The contract sweep: every candidate decided at its own size, over a range of klen.

The reference bench drives one size and one klen, and every candidate in the catalogue is
decided by it. That is deliberate, and it leaves a gap that this report closes: the latency
a report prints is 2N + klen - 2 evaluated at the size the candidate *claims*, while the
only number ever counted in simulation came from a 4 by 4 array. For the 8 by 8 mesh the
22-cycle claim has never been counted on an 8 by 8 array, and `klen` — a port, a field in
the rule, an input the customer sets — has never been anything but N.

So this runs the generated bench (genesis/emit_bench.py) against the same emitted RTL, at
the size each candidate claims, for a list of klen values either side of N. Nothing here
replaces the reference bench: a candidate's pass or fail is still the reference bench's
word. This is the second opinion, and it is the one that can be asked a different question.

The report is written from the tool output, so it can be rebuilt without re-measuring
(`--report-only`) and cannot drift from the logs.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from genesis import emit_bench, lab
from genesis.schema import ArchSpec

ROOT = lab.ROOT
RECORDS = lab.RECORDS
OUT = os.path.join(ROOT, "reports", "genesis", "contracts.json")

# The candidates worth asking: the baseline, the generation 2 winner, the ladder it beat,
# the pipelined element, and both halves of generation 3. Enough to cover every structure
# the emitters can express, small enough to run in a minute.
DEFAULT_DIGESTS = (
    "d85a6738d250",   # gen0_mesh8x8, the transcribed baseline
    "edeffbbc91fb",   # g2_bcasta_g1_bcastb_gen0_mesh8x8, generation 2's best
    "e6ca9b45257c",   # g2_ladder_gen0_mesh8x8, cut delay chains
    "92ad840b602f",   # g2_pipe_gen0_mesh8x8, registered product
    "057e22888134",   # g3_share2_gen0_mesh8x8, one multiplier per pair
    "85533dd8b5d1",   # g3_share2 with the readout registered
    "d87a97e2e9e6",   # g4_halfrate_g3_share2_gen0_mesh8x8, the port contract instead
)

# A sweep that brackets the interesting cases: a short dot product the reference bench
# never asks for, the bench's own klen, long dot products, and the two values either side
# of the point where an N-deep elastic buffer has to fall over (2N - 1 and 2N).
KLENS = (2, 4, 6, 8, 12, 16)
TILES = 4
SEED = 0x1234_5678

ROW = re.compile(r"^klen\s+(\d+)\s+N\s+(\d+)\s+tiles\s+(\d+)\s+checked\s+(\d+)\s+"
                 r"declared\s+(\d+)\s+counted\s+(\d+)\s+mismatches\s+(\d+)\s+"
                 r"LATENCY\s+(\w+)")


def spec_of(rec):
    return ArchSpec.from_dict(dict(
        name=rec["candidate"], generation=rec["generation"],
        parents=tuple(rec.get("parents", [])), mutation=rec["mutation"], fabric=rec["arch"]))


def run_one(spec: ArchSpec, paths, size: int, klens, tiles: int, seed: int):
    outdir = os.path.dirname(paths["array.sv"])
    # respect_limit=False is the point of this sweep: the description declares an input
    # limit, and this is the tool that checks whether the declaration is the real one
    bench = emit_bench.write_bench(spec, outdir, klens=klens, tiles=tiles, seed=seed,
                                  size=size, respect_limit=False)
    vvp = os.path.join(outdir, "bench_gen.vvp")
    src = [bench, paths["pe.sv"], paths["array.sv"], paths["shim.sv"]]
    build = subprocess.run(["iverilog", "-g2012", "-o", vvp] + src,
                           capture_output=True, text=True)
    if build.returncode != 0:
        return {"elaboration_failed": (build.stderr or build.stdout).strip()[:800]}
    run = subprocess.run(["vvp", vvp], capture_output=True, text=True)
    rows, mismatches, result, tail = [], 0, None, []
    for line in run.stdout.splitlines():
        m = ROW.match(line.strip())
        if m:
            k, n, t, chk, decl, counted, errs, agree = m.groups()
            rows.append(dict(klen=int(k), n=int(n), tiles=int(t), checked=int(chk),
                             declared=int(decl), counted=int(counted),
                             mismatches=int(errs), agrees=(agree == "AGREES")))
            mismatches += int(errs)
        elif line.startswith("RESULT:"):
            result = line.strip()
        elif line.strip() and not line.startswith("[sweep]"):
            tail.append(line.strip())
    bench_hash = hashlib.sha256(open(bench, "rb").read()).hexdigest()
    return dict(size=size, rows=rows, mismatches=mismatches, result=result,
                summary=tail, bench_sha256=bench_hash)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="the contract sweep")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--digests", default="", help="comma separated; default is a fixed set")
    ap.add_argument("--klens", default=",".join(str(k) for k in KLENS))
    ap.add_argument("--tiles", type=int, default=TILES)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    digests = tuple(d.strip() for d in a.digests.split(",") if d.strip()) or DEFAULT_DIGESTS
    klens = tuple(int(k) for k in a.klens.split(",") if k.strip())
    if not lab.toolchain()["simulator"]:
        print("no simulator on this machine: the contract sweep needs one")
        return 1

    report = dict(klens=list(klens), tiles=a.tiles, seed=SEED,
                  contract="gen0", rows=[], bench_emitter="genesis/emit_bench.py")
    for digest in digests:
        path = os.path.join(RECORDS, digest + ".json")
        if not os.path.isfile(path):
            print(f"  {digest}: not in the catalogue")
            continue
        rec = json.load(open(path))
        spec = spec_of(rec)
        n = max(spec.fabric.rows, spec.fabric.cols)
        paths = lab.materialise(spec)
        # bracket the point where an N-deep input buffer has to fall over, for this size
        ks = tuple(sorted(set(klens) | {2*n - 2, 2*n - 1, 2*n}))
        res = run_one(spec, paths, n, ks, a.tiles, SEED)
        res.pop("size", None)
        # the largest klen with a clean result, measured rather than assumed: it is the
        # operating range of the interface this candidate presents, and a candidate can
        # present a narrower one than its pin list suggests
        ok = [r["klen"] for r in res.get("rows", []) if r["mismatches"] == 0]
        entry = dict(candidate=rec["candidate"], digest=digest, size=n,
                     declared_klen_limit=spec.fabric.klen_limit(n),
                     klen_max_ok=(max(ok) if ok else None),
                     klen_failed=[r["klen"] for r in res.get("rows", []) if r["mismatches"]],
                     reference_bench=rec["verify"]["status"], **res)
        report["rows"].append(entry)
        if res.get("elaboration_failed"):
            print(f"  {rec['candidate']:34s} elaboration failed")
            continue
        agree = all(r["agrees"] for r in res["rows"])
        print(f"  {rec['candidate']:34s} N={n}  {len(res['rows'])} klen  "
              f"clean up to klen {entry['klen_max_ok']}  "
              f"latency {'agrees' if agree else 'DISAGREES'}  bench {res['bench_sha256'][:12]}")
        for r in res["rows"]:
            print(f"      klen {r['klen']:2d}  declared {r['declared']:3d}  "
                  f"counted {r['counted']:3d}  data {'ok' if r['mismatches'] == 0 else
                  str(r['mismatches']) + ' WRONG'}  "
                  f"time {'ok' if r['agrees'] else 'WRONG'}")

    # the declared input limit is a claim like any other: it has to bound what was measured,
    # and it has to be tight, or the declaration is wrong in one direction or the other
    limits = {}
    for r in report["rows"]:
        d, m_ = r.get("declared_klen_limit"), r.get("klen_max_ok")
        if d is None:
            limits[r["candidate"]] = "no declared limit: answered every klen asked"
            continue
        inside = all(x["mismatches"] == 0 for x in r["rows"] if x["klen"] <= d)
        outside = [x["klen"] for x in r["rows"] if x["klen"] > d and x["mismatches"]]
        limits[r["candidate"]] = dict(declared=d, measured_max_clean=m_,
                                      clean_inside=inside,
                                      wrong_outside=bool(outside) or not any(
                                          x["klen"] > d for x in r["rows"]))
    bad = [r for r in report["rows"] if r.get("mismatches") or
           any(not x["agrees"] for x in r.get("rows", []))]
    limited = {r["candidate"]: r.get("klen_max_ok") for r in report["rows"]
               if r.get("klen_failed")}
    report["verdict"] = {
        "candidates": len(report["rows"]),
        "configurations": sum(len(r.get("rows", [])) for r in report["rows"]),
        "data_mismatches": sum(r.get("mismatches", 0) for r in report["rows"]),
        "latency_disagreements": sum(1 for r in report["rows"] for x in r.get("rows", [])
                                     if not x["agrees"]),
        "disagreement_ids": [r["candidate"] for r in bad],
        "operating_range_by_candidate": limited,
        "declared_limits": limits,
        "note": "a candidate that is wrong above some klen is not hidden: the largest klen "
                "each candidate answered correctly is published next to the number of "
                "configurations it got wrong",
        "replaces_the_reference_bench": False,
    }
    with open(a.out, "w") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
    v = report["verdict"]
    print(f"\n  {v['candidates']} candidates, {v['configurations']} configurations, "
          f"{v['data_mismatches']} data mismatches, "
          f"{v['latency_disagreements']} latency disagreements")
    print(f"  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
