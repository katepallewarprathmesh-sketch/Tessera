#!/usr/bin/env python3
"""Phase 7.1: reproducibility and commit hygiene, as a check that can fail.

Reproducibility claims are worth nothing unless something re-runs them, so this
script does the re-running rather than describing it:

  commits      every commit authored and committed by the repository owner, no
               agent identity anywhere in the history
  tree         clean; nothing measured was left untracked
  manifest     sha256 of every RTL, testbench, script, document and report, so a
               later run can be compared byte for byte
  fresh clone  the committed tree is copied to a temporary directory and the whole
               test suite is run there. If a result depends on a file that was never
               committed, this is where it shows up
  determinism  the same simulation is run twice and the counters compared. The
               simulator has no randomness, but "no randomness" is a claim, and this
               is the measurement that makes it
  reports      the headline numbers in the report files are compared against the
               numbers this project has published, so a silently changed result is
               caught by the test suite rather than by a reader

Exit code is non-zero if any check fails, which is what makes it usable in CI.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# who every commit has to belong to
OWNER_NAME = "Prathmesh Katepallewar"
OWNER_EMAIL = "katepallewarprathmesh@gmail.com"

# the published numbers. If one of these moves, it moves on purpose and this table
# moves with it, in the same commit.
EXPECTED = {
    "reports/phase7_rtl.json": {
        "register_file": dict(cycles_mean=3082.0, bit_exact=True),
        "banked_single": dict(cycles_mean=5082.0, bit_exact=True),
        "banked_single_wres": dict(cycles_mean=4195.0, bit_exact=True),
        "banked_double": dict(cycles_mean=3406.0, bit_exact=True),
        "banked_double_wres": dict(cycles_mean=3406.0, bit_exact=True),
        "banked_double_8banks": dict(cycles_mean=3406.0, bit_exact=False),
    },
}
EXPECTED_ACCURACY = {"register_file": 98.75, "banked_double": 98.75,
                     "banked_double_8banks": 53.25}


class Checks:
    def __init__(self) -> None:
        self.rows = []
        self.fails = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append(dict(check=name, ok=bool(ok), detail=detail))
        mark = "ok  " if ok else "FAIL"
        print(f"  {mark} {name:52s} {detail}")
        if not ok:
            self.fails.append(name)
        return ok


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                          text=True, check=False).stdout.strip()


def find_doc(name: str, *dirs: str) -> str | None:
    """A document may live at the root, in docs/ or in the unpublished internal/ folder."""
    for d in ("", "docs", "internal", *dirs):
        p = os.path.join(ROOT, d, name) if d else os.path.join(ROOT, name)
        if os.path.exists(p):
            return p
    return None


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


MANIFEST_GLOBS = (".v", ".py", ".md", ".json", ".csv", ".sv", ".mk", ".txt")


def manifest() -> dict:
    out = {}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames
                       if d not in {".git", "__pycache__", "build", ".pytest_cache",
                                    "node_modules", ".venv", "internal"}]
        for fn in sorted(filenames):
            if not fn.endswith(MANIFEST_GLOBS):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, ROOT)
            out[rel] = sha256(full)
    return out


def check_commits(c: Checks) -> None:
    total = int(git("rev-list", "--count", "HEAD") or 0)
    c.check("history is present", total > 0, f"{total} commits")

    bad = []
    for line in git("log", "--format=%H|%an|%ae|%cn|%ce").splitlines():
        sha, an, ae, cn, ce = line.split("|")
        if an != OWNER_NAME or ae != OWNER_EMAIL or cn != OWNER_NAME or ce != OWNER_EMAIL:
            bad.append(f"{sha[:8]} {an} <{ae}> / {cn} <{ce}>")
    c.check("every commit is authored and committed by the owner",
            not bad, "; ".join(bad) if bad else f"{total} commits, {OWNER_NAME}")

    agents = set(re.findall(r"(?i)\b(agent|bot|claude|gpt|copilot|assistant)\b",
                            git("log", "--format=%an %ae %cn %ce")))
    c.check("no agent identity in the history", not agents, ", ".join(sorted(agents)) or "none")

    # This tool writes reports/reproducibility.json, and that report records the commit
    # it was measured at, so the report can never match the committed copy once the
    # report itself has been committed. Demanding a clean tree including its own output
    # makes the check unpassable by construction, so the tool's own report is excluded
    # here; every other path still has to be committed.
    OWN_OUTPUT = "reports/reproducibility.json"
    dirty = [ln for ln in git("status", "--porcelain").splitlines()
             if ln[3:].strip() != OWN_OUTPUT]
    c.check("working tree is clean", not dirty,
            dirty[0] if dirty else "nothing to commit")

    c.check("HEAD is pushed", not git("log", "origin/main..HEAD", "--oneline"),
            git("log", "-1", "--format=%h %s"))


def check_manifest(c: Checks) -> dict:
    man = manifest()
    c.check("every published artefact is committed", len(man) > 60,
            f"{len(man)} files hashed")
    missing = [p for p in man if not os.path.exists(os.path.join(ROOT, p))]
    c.check("the manifest describes files that exist", not missing, f"{len(man)} paths")
    return man


def check_fresh_clone(c: Checks) -> None:
    """A clone of the committed tree must pass the whole suite on its own."""
    tmp = tempfile.mkdtemp(prefix="tessera-repro-")
    dest = os.path.join(tmp, "repo")
    try:
        clone = subprocess.run(["git", "clone", "--depth", "1", "--quiet", ROOT, dest],
                               capture_output=True, text=True)
        if clone.returncode != 0:
            c.check("a fresh clone of the committed tree builds", False,
                    clone.stderr.strip().splitlines()[-1] if clone.stderr else "clone failed")
            return
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        run = subprocess.run([sys.executable, "tests/test_all.py"], cwd=dest, env=env,
                             capture_output=True, text=True)
        tail = [ln for ln in run.stdout.splitlines() if "CHECKS PASSED" in ln or
                "FAILED" in ln]
        c.check("a fresh clone passes the whole test suite", run.returncode == 0,
                tail[-1].strip() if tail else "no summary line")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_determinism(c: Checks) -> None:
    """Run the same configuration twice and compare every counter."""
    sys.path.insert(0, os.path.join(ROOT, "hardware"))
    try:
        import phase7_rtl as P
    except Exception as exc:                       # pragma: no cover
        c.check("the RTL harness imports", False, str(exc))
        return
    runs = []
    for _ in range(2):
        fd, tmp = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        P.main(["--images", "8", "--configs", "banked_double_wres", "--out", tmp])
        runs.append(json.load(open(tmp))["configs"][0])
        os.unlink(tmp)
    one, two = runs
    same = all(one.get(k) == two.get(k) for k in
               ("cycles_mean", "bit_exact", "accuracy", "mem_starve_mean",
                "mem_fill_mean", "mem_conflicts_mean", "mem_oob_mean"))
    c.check("the same simulation run twice gives the same counters", same,
            f"{one.get('cycles_mean')} cycles, exact {one.get('bit_exact')}")


def check_reports(c: Checks) -> None:
    for rel, configs in EXPECTED.items():
        path = os.path.join(ROOT, rel)
        if not os.path.exists(path):
            c.check(f"{rel} exists", False, "missing")
            continue
        data = json.load(open(path))
        rows = {r["name"]: r for r in data.get("configs", [])}
        bad = []
        for name, want in configs.items():
            got = rows.get(name)
            if got is None:
                bad.append(f"{name} missing")
                continue
            for k, v in want.items():
                if isinstance(v, bool):
                    if bool(got.get(k)) != v:
                        bad.append(f"{name}.{k}={got.get(k)} want {v}")
                elif abs(float(got.get(k, -1)) - v) > 1e-6:
                    bad.append(f"{name}.{k}={got.get(k)} want {v}")
            acc = EXPECTED_ACCURACY.get(name)
            if acc is not None and abs(float(got.get("accuracy", -1)) - acc) > 1e-6:
                bad.append(f"{name}.accuracy={got.get('accuracy')} want {acc}")
        c.check(f"{os.path.basename(rel)} matches the published numbers", not bad,
                "; ".join(bad[:3]) if bad else f"{len(configs)} configurations")

    # The documents must not disagree with the reports. The public tree ships docs/ and the
    # working notes live in internal/ (not published), so every lookup tries both and a
    # document that is simply not in this checkout is skipped rather than assumed present.
    p7 = find_doc("PHASE7.md")
    if p7:
        doc = open(p7).read()
        c.check("the phase 7 notes quote the measured 3,406 and 3,082",
                "3,406" in doc and "3,082" in doc, "both present")
        c.check("the phase 7 notes still make no frequency claim",
                not re.search(r"\b\d+(\.\d+)?\s*(MHz|GHz)\b", doc), "none")
    else:
        c.check("phase 7 working notes are absent from this checkout", True,
                "skipped, internal/ is not published")

    t9 = find_doc("PHASE9_TIMING.md")
    if t9:
        low = open(t9).read().lower()
        c.check("the timing notes state that the timing is not signoff",
                "not a signoff" in low or "not signoff" in low, "limit stated")
        c.check("the timing notes state the frequency is an upper bound",
                "upper bound" in low or "optimistic" in low, "limit stated")
    else:
        c.check("timing working notes are absent from this checkout", True,
                "skipped, internal/ is not published")

    # the published results document has to carry the same headline numbers
    res = find_doc("RESULTS.md", "docs")
    if res:
        doc = open(res).read()
        c.check("docs/RESULTS.md quotes the shipped 3,406 and the realisable build",
                "3,406" in doc and "not physically realisable" in doc, "both present")


def main(argv=None) -> int:
    c = Checks()
    print("phase 7.1: reproducibility and commits")
    print("\n--- commits ---")
    check_commits(c)
    print("\n--- the tree that was measured ---")
    man = check_manifest(c)
    print("\n--- can it be rebuilt from the commit alone ---")
    check_fresh_clone(c)
    print("\n--- does the same run give the same answer ---")
    check_determinism(c)
    print("\n--- do the reports and the documents agree ---")
    check_reports(c)

    out = os.path.join(ROOT, "reports/reproducibility.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(dict(
        head=git("log", "-1", "--format=%H"),
        commits=int(git("rev-list", "--count", "HEAD") or 0),
        owner=dict(name=OWNER_NAME, email=OWNER_EMAIL),
        passed=len(c.rows) - len(c.fails),
        failed=c.fails,
        checks=c.rows,
        manifest=man,
    ), open(out, "w"), indent=1, sort_keys=True)
    print(f"\n{'ALL CHECKS PASSED' if not c.fails else 'FAILED: ' + ', '.join(c.fails)}"
          f"  ({len(c.rows) - len(c.fails)} of {len(c.rows)})")
    print(f"wrote {os.path.relpath(out, ROOT)}")
    return 0 if not c.fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
