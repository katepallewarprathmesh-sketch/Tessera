"""The command line: the product's front door.

    python3 -m genesis list                 candidates measured so far
    python3 -m genesis show <digest>        the description, one screen
    python3 -m genesis emit <digest>        regenerate the RTL from the description
    python3 -m genesis evaluate --gen0      generate, verify, map, record
    python3 -m genesis reevaluate --stale   re-measure the records older than a contract
    python3 -m genesis reevaluate --stale --prune   ... and drop the ids they replaced
    python3 -m genesis bundle [<digest>]    sign the evidence for a candidate
    python3 -m genesis verify <bundle>      re-derive every claim [--rerun]
    python3 -m genesis front                the Pareto front from the records
    python3 -m genesis catalogue            every record, one line each

Exit codes are part of the interface: 0 means the thing asked for is true, 1 means it is
not. A pipeline that runs `genesis verify` in CI therefore fails when a claim stops being
supported by the artifacts behind it, which is the entire point of the ledger.
"""

from __future__ import annotations

import json
import os
import sys
from typing import List

from genesis import lab, ledger
from genesis.schema import ArchSpec, gen0, describe


def _records() -> List[dict]:
    if not os.path.isdir(lab.RECORDS):
        return []
    out = []
    for name in sorted(os.listdir(lab.RECORDS)):
        if name.endswith(".json"):
            out.append(json.load(open(os.path.join(lab.RECORDS, name))))
    return out


def cmd_list(argv: List[str]) -> int:
    rows = _records()
    if not rows:
        print("no candidates have been measured yet: run `python3 -m genesis evaluate --gen0`")
        return 1
    print(f"{'candidate':30s} {'digest':14s} {'gen':>4s} {'bench':>6s} {'cells':>8s}")
    for r in sorted(rows, key=lambda r: (r["generation"], r["candidate"])):
        v = r.get("verify", {})
        s = r.get("synth", {})
        print(f"{r['candidate']:30s} {r['digest']:14s} {r['generation']:4d} "
              f"{v.get('status', '?'):>6s} {str(s.get('cells', '-')):>8s}")
    return 0


def cmd_show(argv: List[str]) -> int:
    if not argv:
        print("usage: show <digest>")
        return 1
    for r in _records():
        if r["digest"] == argv[0] or r["candidate"] == argv[0]:
            print(describe(ArchSpec.from_dict(dict(
                name=r["candidate"], generation=r["generation"],
                parents=tuple(r.get("parents", [])), mutation=r["mutation"],
                fabric=r["arch"]))))
            print(json.dumps(r, indent=1, sort_keys=True))
            return 0
    print(f"no candidate {argv[0]!r}")
    return 1


def cmd_emit(argv: List[str]) -> int:
    if not argv:
        print("usage: emit <digest|--gen0> [--outdir DIR]")
        return 1
    spec = gen0() if argv[0] == "--gen0" else None
    if spec is None:
        for r in _records():
            if r["digest"] == argv[0] or r["candidate"] == argv[0]:
                spec = ArchSpec.from_dict(dict(
                    name=r["candidate"], generation=r["generation"],
                    parents=tuple(r.get("parents", [])), mutation=r["mutation"],
                    fabric=r["arch"]))
                break
    if spec is None:
        print(f"no candidate {argv[0]!r}")
        return 1
    outdir = argv[argv.index("--outdir") + 1] if "--outdir" in argv else None
    paths = lab.materialise(spec)
    if outdir:
        os.makedirs(outdir, exist_ok=True)
        for name, path in paths.items():
            with open(path) as src, open(os.path.join(outdir, name), "w") as dst:
                dst.write(src.read())
        print(f"{len(paths)} files written to {outdir}")
    else:
        print("\n".join(sorted(paths.values())))
    return 0


def cmd_evaluate(argv: List[str]) -> int:
    spec = None
    if "--gen0" in argv:
        spec = gen0()
    elif "--spec" in argv:
        spec = ArchSpec.from_json(open(argv[argv.index("--spec") + 1]).read())
    if spec is None:
        print("usage: evaluate --gen0 | --spec FILE [--no-synth]")
        return 1
    rec = lab.evaluate(spec, synth="--no-synth" not in argv)
    print(json.dumps({"candidate": rec["candidate"], "digest": rec["digest"],
                      "verify": rec["verify"], "synth": rec.get("synth")},
                     indent=1, sort_keys=True))
    return 0 if rec["verify"]["status"] == "pass" else 1


def cmd_bundle(argv: List[str]) -> int:
    digests = [argv[0]] if argv and not argv[0].startswith("-") else [r["digest"] for r in _records()]
    made = 0
    for d in digests:
        try:
            path = ledger.write_bundle(d)
        except (FileNotFoundError, ledger.NothingToSign) as e:
            print(f"  {d}: {e}")
            continue
        b = json.load(open(path))
        print("  " + ledger.summary(b))
        made += 1
    print(f"{made} bundle(s) in reports/genesis/bundles/")
    return 0 if made else 1


def cmd_verify(argv: List[str]) -> int:
    if not argv:
        paths = [os.path.join(ledger.BUNDLES, n) for n in sorted(os.listdir(ledger.BUNDLES))] \
            if os.path.isdir(ledger.BUNDLES) else []
    else:
        paths = argv
    if not paths:
        print("no bundles: run `python3 -m genesis bundle` first")
        return 1
    rerun = "--rerun" in argv
    paths = [p for p in paths if not p.startswith("-")]
    bad = 0
    for p in paths:
        ok, problems, bundle = ledger.verify_bundle(p, rerun=rerun)
        mark = "ok  " if ok else "FAIL"
        print(f"  {mark} {ledger.summary(bundle)}")
        for problem in problems:
            print(f"       - {problem}")
        bad += 0 if ok else 1
    print(f"{len(paths) - bad}/{len(paths)} bundles verified"
          + (" (with a rebuild and resimulation)" if rerun else ""))
    return 0 if bad == 0 else 1


def cmd_reevaluate(argv: List[str]) -> int:
    """Bring old records up to the current contract by measuring them again.

    A record written before a field existed is not edited: it is re-generated from its own
    description and measured afresh, so every number in it still comes from a tool. Without
    this the catalogue quietly accumulates records that cannot be compared to new ones.
    """
    if "--stale" not in argv:
        print("usage: reevaluate --stale [--prune]")
        return 1
    stale = [r for r in _records()
             if r.get("synth", {}).get("status") == "ok" and lab.objective(r) is None]
    if not stale:
        print("every mapped record already carries a declared latency")
        return 0
    print(f"{len(stale)} record(s) predate the latency contract; re-measuring, not editing")
    moved = []
    for r in stale:
        spec = ArchSpec.from_dict(dict(
            name=r["candidate"], generation=r["generation"],
            parents=tuple(r.get("parents", [])), mutation=r["mutation"], fabric=r["arch"]))
        rec = lab.evaluate(spec, synth=True)
        o = lab.objective(rec) or {}
        note = ""
        if spec.digest() != r["digest"]:
            # the description gained a field since this record was written, so its stored id
            # no longer reproduces itself. The fresh measurement is the record that stands.
            note = f"  (id now {spec.digest()}; {r['digest']} superseded)"
            moved.append((r["digest"], spec.digest()))
        print(f"  {r['candidate']:30s} {r['digest']:14s} {rec['verify']['status']:>5s} "
              f"{str(rec.get('synth', {}).get('cells', '-')):>8s} cells "
              f"{o.get('latency_cycles', '-')} cycles{note}")
    if moved and "--prune" in argv:
        for old, new in moved:
            for path in (os.path.join(lab.RECORDS, old + ".json"),
                         os.path.join(ledger.BUNDLES, old + ".json")):
                if os.path.isfile(path):
                    os.remove(path)
                    print(f"  removed {os.path.relpath(path, lab.ROOT)}, superseded by {new}")
    elif moved:
        print(f"  {len(moved)} superseded record(s) kept: add --prune to remove them, "
              f"their replacement is measured and signed")
    return 0


def cmd_front(argv: List[str]) -> int:
    """One front per fabric size.

    A 2x2 array finishing a 2x2 problem in four cycles is not a better machine than an 8x8
    array finishing an 8x8 problem in twenty two: the work per tile differs, so putting them
    on one axis would make every probe look like a breakthrough. Size groups keep the
    comparison honest, and the count of excluded records is printed rather than hidden.
    """
    rows = _records()
    groups: dict = {}
    for r in rows:
        f = r.get("arch") or {}
        groups.setdefault((f.get("rows"), f.get("cols")), []).append(r)
    printed = 0
    for (nr, nc) in sorted(groups, key=lambda k: (-(k[0] or 0) * (k[1] or 0), str(k))):
        members = groups[(nr, nc)]
        front = lab.pareto(members)
        scored = [r for r in members if lab.objective(r)]
        unscored = [r for r in members if (r.get("synth") or {}).get("status") == "ok"
                    and lab.objective(r) is None]
        if not front:
            continue
        key = {r["digest"]: r for r in members}
        print(f"{nr}x{nc} fabric, Pareto front on (latency, cells), measured not estimated:")
        for dig in front:
            r = key[dig]
            o = lab.objective(r)
            print(f"  {r['candidate']:30s} {dig:14s} {o['latency_cycles']:5.0f} cycles"
                  f"  {o['cells']:8.0f} cells  {o['area_um2']:9.1f} um2")
        print(f"  {len(scored)} candidate(s) measured on both axes, "
              f"{len(unscored)} mapped candidate(s) excluded for having no declared latency")
        printed += 1
    if not printed:
        print("no candidate has a passing bench, a cell count and a declared latency")
        return 1
    return 0


def cmd_catalogue(argv: List[str]) -> int:
    rows = _records()
    print(f"{len(rows)} candidates, {sum(1 for r in rows if r['verify']['status'] == 'pass')}"
          f" passing the bench, {sum(1 for r in rows if r.get('synth', {}).get('status') == 'ok')}"
          f" mapped")
    for r in rows:
        v, s = r.get("verify", {}), r.get("synth", {})
        print(f"  gen{r['generation']} {r['candidate']:30s} {r['digest']:14s} "
              f"{v.get('status'):>10s} {str(s.get('cells', '-')):>8s}")
    return 0


COMMANDS = {
    "list": cmd_list, "show": cmd_show, "emit": cmd_emit, "evaluate": cmd_evaluate,
    "reevaluate": cmd_reevaluate, "bundle": cmd_bundle, "verify": cmd_verify,
    "front": cmd_front,
    "catalogue": cmd_catalogue,
}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd not in COMMANDS:
        print(f"unknown command {cmd!r}; one of {', '.join(sorted(COMMANDS))}")
        return 1
    return COMMANDS[cmd](rest)


if __name__ == "__main__":
    sys.exit(main())
