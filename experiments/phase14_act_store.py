"""Phase 14: price the activation store as memory, then prove it equivalent.

Two questions, two answers, both from something that ran:

  what does banking cost?   hardware/act_store.py replays a recorded batch of real
                            store traffic through a 16 bank store with one access a
                            bank a cycle. It counts the reads, the writes, the writes
                            that land inside one line, and the cycles where a write
                            wants the bank the read is using.

  is it still the same store? chip/tb/tb_act_sram.v drives the register file and the
                            banked store with that same trace and compares every wide
                            read, then walks all 512 lines of both and compares them
                            word for word.

    python3 experiments/phase14_act_store.py              # runs both, writes the report
    python3 experiments/phase14_act_store.py --keep       # also keeps the bench log

The report lands in reports/phase14_act_sram.json and is what experiments/measure_db.py
reads, so these numbers keep their evidence like every other number in the tree.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

RTL = ["chip/rtl/act_mem.v", "chip/rtl/act_mem_sram.v", "chip/rtl/sram_1r1w.v"]
TB = "chip/tb/tb_act_sram.v"
TRACE = os.path.join(ROOT, "reports", "act_trace.txt.gz")


def _eda_path() -> str:
    path = os.environ.get("PATH", "")
    oss = os.path.expanduser("~/.cache/eda/oss-cad-suite/bin")
    return (oss + ":" + path) if os.path.isdir(oss) and oss not in path else path


def run_bench(trace: str, keep: bool = False) -> dict:
    """Compile and run the equivalence bench against a trace."""
    os.environ["PATH"] = _eda_path()
    for tool in ("iverilog", "vvp"):
        if shutil.which(tool) is None:
            return dict(ok=False, reason="no Icarus Verilog here, so no RTL claim is made",
                        tier_missing=True)
    wd = tempfile.mkdtemp(prefix="act_sram_")
    # the bench wants plain text; the committed trace is gzipped
    dst = os.path.join(wd, "act_trace.txt")
    if trace.endswith(".gz"):
        import gzip
        with gzip.open(trace, "rb") as fi, open(dst, "wb") as fo:
            shutil.copyfileobj(fi, fo)
    else:
        shutil.copy(trace, dst)
    vvp_out = os.path.join(wd, "tb.vvp")
    cmd = ["iverilog", "-g2012", "-o", vvp_out, os.path.join(ROOT, TB)]
    cmd += [os.path.join(ROOT, f) for f in RTL]
    b = subprocess.run(cmd, capture_output=True, text=True)
    if b.returncode != 0:
        return dict(ok=False, reason="compile failed", log=b.stderr[-1200:])
    r = subprocess.run(["vvp", vvp_out], cwd=wd, capture_output=True, text=True)
    log = r.stdout + r.stderr
    if keep:
        with open(os.path.join(ROOT, "reports", "phase14_bench.log"), "w", encoding="utf-8") as fh:
            fh.write(log)

    def grab(pattern: str, text: str, default=None):
        m = re.search(pattern, text)
        return m.group(1) if m else default

    out = dict(ok="ACT SRAM OK" in log, raw=log.strip().splitlines()[-6:])
    out["cycles"] = int(grab(r"TRACE\s+cycles (\d+)", log, 0))
    m = re.search(r"SWEEP\s+lines (\d+)\s+fully defined (\d+)\s+defined bits (\d+)", log)
    if m:
        out["lines_swept"] = int(m.group(1))
        out["lines_defined"] = int(m.group(2))
        out["defined_bits"] = int(m.group(3))
    out["reads"] = int(grab(r"READS\s+(\d+)", log, 0))
    m = re.search(r"BLOCK\s+bench (\d+)\s+store (\d+)", log)
    if m:
        out["bank_collisions_bench"] = int(m.group(1))
        out["bank_collisions_store"] = int(m.group(2))
    m = re.search(r"WRITES\s+(\d+)\s+deferred (\d+)\s+blocked by read (\d+)\s+forwarded (\d+)"
                  r"\s+split (\d+)\s+stalled (\d+)\s+lane (\d+)", log)
    if m:
        out["writes"] = int(m.group(1))
        out["deferred"] = int(m.group(2))
        out["blocked"] = int(m.group(3))
        out["forwarded"] = int(m.group(4))
        out["split"] = int(m.group(5))
        out["stalled"] = int(m.group(6))
        out["lane_reads"] = int(m.group(7))
    out["mismatches"] = int(grab(r"ACT SRAM FAIL: (\d+) mismatches", log, 0))
    if "ACT SRAM OK" in log:
        out["mismatches"] = 0
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="phase 14, the activation store as memory")
    ap.add_argument("--keep", action="store_true", help="keep the bench log in reports/")
    ap.add_argument("--trace", default=TRACE)
    args = ap.parse_args(argv)

    if not os.path.exists(args.trace):
        print(f"  no trace at {args.trace}")
        print("  run: python3 hardware/act_trace_dump.py")
        return 1

    from hardware.act_store import analyse, read_trace

    trace = read_trace(args.trace)
    rep = analyse(trace)
    print("  banking study, one batch of real traffic")
    print(f"    cycles traced          {rep.cycles:6,}")
    print(f"    wide reads             {rep.read_cycles:6,}")
    print(f"    wide writes            {rep.write_cycles:6,}   "
          f"{rep.aligned_writes:,} inside one line, {rep.split_writes:,} straddling two")
    print(f"    host loads             {rep.host_cycles:6,}")
    print(f"    writes blocked by read {rep.write_blocked_by_read:6,}")
    print(f"    read of a pending line {rep.read_write_same_line:6,}")

    bench = run_bench(args.trace, keep=args.keep)
    if bench.get("tier_missing"):
        print("  " + bench["reason"])
        return 1
    print("  equivalence bench")
    for line in bench.get("raw", []):
        print("    " + line)
    if not bench["ok"]:
        print("  the bench did not agree, so nothing is recorded")
        return 1

    report = {
        "phase": 14,
        "what": "the activation store as a banked memory a compiler would build",
        "store": {"banks": 16, "width_bits": 64, "lines_per_bank": 32,
                  "words": 4096, "word_bits": 8, "lines": 512,
                  "macro": "sram_1r1w, one read and one write port per bank"},
        "banking_study": rep.as_dict(),
        "equivalence": bench,
        "config": {"BANKED": 1, "DBUF": 1, "BANKS": 16, "SRAM": 1, "WRES": 1, "ACTSRAM": 1},
        "trace": {"file": "reports/act_trace.txt.gz", "cycles": rep.cycles,
                  "images": 8, "source": "chip/tb/tb_network.v +ACTTRACE"},
        "network": {
            "report": "phase14_network.json",
            "what": "the same store inside the datapath, 400 held out images, "
                    "reports/phase14_network.json",
        },
        "not_measured": [
            "macro access time in picoseconds: no memory compiler in this environment",
            "macro area: the 16 bank geometry is synthesizable but not placed",
        ],
    }
    out = os.path.join(ROOT, "reports", "phase14_act_sram.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
