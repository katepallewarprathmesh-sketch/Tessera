"""Capture one batch of real activation store traffic, for the phase 14 banking study.

The store is the one thing in the datapath whose access pattern cannot be read off the
code with confidence, because it depends on how the sequencer, the requantiser and the
DMA interleave at run time. So it is recorded instead of assumed: the whole network
runs for one batch of eight digits, the testbench writes every cycle's accesses to
act_trace.txt, and hardware/act_store.py prices a banked store against that trace.

    python3 hardware/act_trace_dump.py                # writes reports/act_trace.txt

The trace is committed, so the analysis and the equivalence bench can be re-run without
a simulator run. This script exists for the case where the datapath changes and the
trace has to be taken again.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# the shipped configuration: banked, double buffered, 16 banks, macro storage
PARAMS = {"BANKED": 1, "DBUF": 1, "BANKS": 16, "SRAM": 1, "WRES": 1}


def _eda_path() -> str:
    path = os.environ.get("PATH", "")
    oss = os.path.expanduser("~/.cache/eda/oss-cad-suite/bin")
    return (oss + ":" + path) if os.path.isdir(oss) and oss not in path else path


def main() -> int:
    os.environ["PATH"] = _eda_path()
    for tool in ("iverilog", "vvp"):
        if shutil.which(tool) is None:
            print(f"  {tool} is not here, so no trace is taken")
            return 1

    import chip.model.net_int_ref as NIR
    import hardware.rtl_network as RN

    model, q = NIR.load_model()
    params = NIR.fixed_params(model)
    x, _y, _tr, te = NIR.split()
    wd = tempfile.mkdtemp(prefix="act_trace_")
    RN.build_inputs(NIR, x[te[:8]], q, params, wd)

    cmd = ["iverilog", "-g2012", "-o", os.path.join(wd, "net.vvp"),
           os.path.join(RN.TB_DIR, "tb_network.v")]
    for k, v in PARAMS.items():
        cmd += ["-P", f"tb_network.{k}={v}"]
    cmd += [os.path.join(RN.RTL_DIR, f) for f in RN.RTL_FILES]
    b = subprocess.run(cmd, capture_output=True, text=True)
    if b.returncode != 0:
        print("  compile failed:", b.stderr[-600:])
        return 1

    r = subprocess.run(["vvp", os.path.join(wd, "net.vvp"), "+ACTTRACE=1"],
                       cwd=wd, capture_output=True, text=True)
    out = r.stdout + r.stderr
    if "RESULT COMPLETED" not in out:
        print("  simulation did not complete:", out[-600:])
        return 1

    src = os.path.join(wd, "act_trace.txt")
    dst = os.path.join(ROOT, "reports", "act_trace.txt")
    shutil.copy(src, dst)
    print(f"  trace written: {dst}  ({os.path.getsize(dst)} bytes)")
    print("  now run: python3 hardware/act_store.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
