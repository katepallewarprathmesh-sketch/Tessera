"""Run the whole network in RTL and check every layer against the integer reference.

This is the harness behind Phase 1. It writes the shipped INT8 weights, the shipped
quantisation constants and eight digit images into a directory, runs the Verilog
testbench on them, and compares what came out of the simulator against
`chip/model/net_int_ref.py` computed independently in Python.

Four things are compared, and each one has to be bit exact before the run counts
as a pass:

  conv 1 output    288 bytes per image, every channel of every pixel
  conv 2 output    128 bytes per image
  the logits       ten fixed point values per image, unrounded
  the classification  argmax of those logits against the true label

The cycle count and the zero operand count out of the same run are recorded
separately, because a correct result that takes any number of cycles is not a
hardware result.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, Optional

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tools.check_toolchain import _which, detect

RTL_DIR = os.path.join(ROOT, "chip", "rtl")
TB_DIR = os.path.join(ROOT, "chip", "tb")
RTL_FILES = ["npu_top.v", "layer_seq.v", "act_mem.v", "act_mem_sram.v",
             "act_store_any.v", "requant_unit.v", "deep_acc.v",
             "systolic_array.v", "mac_pe.v", "skew_fifo.v",
             "bank_buf_any.v", "bank_buf.v", "bank_buf_sram.v", "sram_1r1w.v",
             "dma_ctrl.v"]

# memory map, mirrored from layer_seq.v
A_IMG = 0
A_CONV1 = 512
A_CONV2 = 2816
W_CONV1 = 0
W_CONV2 = 128
W_DENSA = 1024
W_DENSB = 2048
AMEM = 4096
LOGIT_W = 48


def pack_weights(q: Dict[str, np.ndarray]) -> np.ndarray:
    """Lay the four weight blocks out the way layer_seq addresses them."""
    w = np.zeros(AMEM, dtype=np.int64)
    w1, w2, w3 = q["w1"], q["w2"], q["w3"]
    for k in range(w1.shape[0]):
        for j in range(8):
            w[W_CONV1 + k * 8 + j] = w1[k, j]
    for k in range(w2.shape[0]):
        for j in range(8):
            w[W_CONV2 + k * 8 + j] = w2[k, j]
    for k in range(w3.shape[0]):
        for j in range(8):
            w[W_DENSA + k * 8 + j] = w3[k, j]
        for j in range(2):
            w[W_DENSB + k * 8 + j] = w3[k, 8 + j]
    return w


def pack_image(x_int: np.ndarray) -> np.ndarray:
    """Eight 8 by 8 images, row major, 64 bytes each."""
    a = np.zeros(512, dtype=np.int64)
    for i in range(8):
        a[i * 64:(i + 1) * 64] = x_int[i].reshape(-1)
    return a


def write_hex(path: str, values: np.ndarray, width: int) -> None:
    with open(path, "w") as f:
        for v in np.asarray(values).reshape(-1):
            f.write(f"{int(v) & ((1 << width) - 1):0{(width + 3) // 4}x}\n")


def build_inputs(ref, x_int: np.ndarray, q, params, workdir: str) -> None:
    w = pack_weights(q)
    a = pack_image(x_int)
    write_hex(os.path.join(workdir, "w.hex"), w, 8)
    write_hex(os.path.join(workdir, "a.hex"), a, 8)

    bias = np.zeros(64, dtype=np.int64)
    scale = np.ones(64, dtype=np.int64)
    shift = np.zeros(64, dtype=np.int64)
    relu = np.zeros(3, dtype=np.int64)
    nosh = np.zeros(3, dtype=np.int64)
    sat = np.zeros(3, dtype=np.int64)
    for L, p in enumerate(params):
        for ch in range(16):
            idx = L * 16 + ch
            if ch < len(p["bias_q"]):
                bias[idx] = p["bias_q"][ch]
                scale[idx] = p["scale_q"]
                shift[idx] = p["shift"]
            else:
                bias[idx] = 0
                scale[idx] = 1
                shift[idx] = 0
        relu[L] = int(p["relu"])
        nosh[L] = 1 if p.get("no_shift") else 0
        sat[L] = int(p["clip_hi"])
    write_hex(os.path.join(workdir, "pb.hex"), bias, 32)
    write_hex(os.path.join(workdir, "ps.hex"), scale, 20)
    write_hex(os.path.join(workdir, "psh.hex"), shift, 6)
    write_hex(os.path.join(workdir, "prelu.hex"), relu, 1)
    write_hex(os.path.join(workdir, "pnosh.hex"), nosh, 1)
    write_hex(os.path.join(workdir, "psat.hex"), sat, 48)


def run_rtl(workdir: str, timeout: int = 1800,
            params: Optional[Dict[str, int]] = None) -> Dict[str, object]:
    iverilog, vvp = _which("iverilog"), _which("vvp")
    if not iverilog or not vvp:
        return dict(ok=False, reason="no Icarus Verilog here, so no RTL claim is made",
                    tier_missing=True)
    vvp_out = os.path.join(workdir, "net.vvp")
    cmd = [iverilog, "-g2012", "-o", vvp_out, os.path.join(TB_DIR, "tb_network.v")]
    # -P overrides the testbench's architecture parameters: BANKED/DBUF/BANKS
    for k, v in (params or {}).items():
        cmd += ["-P", f"tb_network.{k}={v}"]
    cmd += [os.path.join(RTL_DIR, f) for f in RTL_FILES]
    b = subprocess.run(cmd, capture_output=True, text=True, cwd=workdir)
    if b.returncode != 0:
        return dict(ok=False, reason="compile failed", log=b.stderr[-1500:])
    r = subprocess.run([vvp, vvp_out], capture_output=True, text=True, cwd=workdir)
    out = r.stdout + r.stderr
    if "RESULT COMPLETED" not in out:
        return dict(ok=False, reason="simulation did not complete", log=out[-1500:])
    stats = {}
    for line in open(os.path.join(workdir, "stats.txt")):
        k, v = line.split()
        stats[k] = int(v)
    a_dump = np.loadtxt(os.path.join(workdir, "a_dump.txt"), dtype=np.int64)
    lo_dump = np.loadtxt(os.path.join(workdir, "lo_dump.txt"), dtype=np.int64)
    return dict(ok=True, stats=stats, a_dump=a_dump, lo_dump=lo_dump, log=out[-400:])


def compare(a_dump: np.ndarray, lo_dump: np.ndarray, ref: Dict[str, np.ndarray],
            n: int = 8) -> Dict[str, object]:
    """Unpack the RTL dump back into tensors and diff it against the reference."""
    q1 = np.zeros((n, 6, 6, 8), dtype=np.int64)
    q2 = np.zeros((n, 4, 4, 8), dtype=np.int64)
    for i in range(n):
        for y in range(6):
            for x in range(6):
                for c in range(8):
                    q1[i, y, x, c] = a_dump[A_CONV1 + i * 288 + (y * 6 + x) * 8 + c]
        for y in range(4):
            for x in range(4):
                for c in range(8):
                    q2[i, y, x, c] = a_dump[A_CONV2 + i * 128 + (y * 4 + x) * 8 + c]
    logits_rtl = lo_dump.reshape(n, 10)

    # the reference keeps the im2col order, row major, so it reshapes to the map
    r1 = ref["q1"].astype(np.int64).reshape(n, 6, 6, 8)
    r2 = ref["q2"].astype(np.int64).reshape(n, 4, 4, 8)
    rl = ref["logits_fp"].astype(np.int64) if "logits_fp" in ref else ref["logits"]

    d1, d2, d3 = np.abs(q1 - r1), np.abs(q2 - r2), np.abs(logits_rtl - rl)
    return dict(
        conv1_exact=bool(np.array_equal(q1, r1)),
        conv2_exact=bool(np.array_equal(q2, r2)),
        logits_exact=bool(np.array_equal(logits_rtl, rl)),
        conv1_max_delta=int(d1.max()), conv1_bad=int((d1 > 0).sum()),
        conv2_max_delta=int(d2.max()), conv2_bad=int((d2 > 0).sum()),
        logits_max_delta=int(d3.max()), logits_bad=int((d3 > 0).sum()),
        checked=dict(conv1=int(r1.size), conv2=int(r2.size), logits=int(rl.size)),
        rtl_argmax=logits_rtl.argmax(1).tolist(),
        ref_argmax=rl.argmax(1).tolist(),
    )


def run_batch(R, c, q, params, X, y, idx, arch: Optional[Dict[str, int]] = None) -> Dict[str, object]:
    """One simulation of eight images through the whole network.

    arch carries the architecture parameters (BANKED/DBUF/BANKS/SRAM/WRES/ACTSRAM);
    None runs the testbench defaults.
    """
    x_int = X[idx]
    ref = R.int_forward(x_int, q, c, params)
    workdir = tempfile.mkdtemp(prefix="tessera_net_")
    try:
        build_inputs(R, x_int, q, params, workdir)
        res = run_rtl(workdir, params=arch)
        if not res["ok"]:
            return dict(ok=False, reason=res["reason"], log=res.get("log", ""),
                        tier_missing=bool(res.get("tier_missing")))
        cmp = compare(res["a_dump"], res["lo_dump"], ref, n=8)
        cmp["ok"] = True
        cmp["stats"] = res["stats"]
        cmp["correct"] = int(np.sum(np.array(cmp["rtl_argmax"]) == y[idx]))
        cmp["n"] = int(len(idx))
        return cmp
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main(argv=None) -> int:
    import argparse
    import chip.model.net_int_ref as R

    ap = argparse.ArgumentParser(description="run the network in RTL and check every layer")
    ap.add_argument("--images", type=int, default=400,
                    help="how many held out images to push through, in batches of eight")
    args = ap.parse_args(argv)

    c, q = R.load_model()
    params = R.fixed_params(c)
    X, y, tr, te = R.split()

    n_img = min(args.images, len(te))
    n_img -= n_img % 8
    batches = [te[i:i + 8] for i in range(0, n_img, 8)]

    print("full network in RTL: input, conv1, conv2, dense, output")
    print(f"  {n_img} held out images in {len(batches)} simulations of eight, "
          f"every layer compared against the integer reference")

    acc = dict(conv1_exact=0, conv2_exact=0, logits_exact=0, correct=0, n=0)
    deltas = dict(conv1=0, conv2=0, logits=0)
    cycles = []
    failures = []
    for bi, idx in enumerate(batches):
        r = run_batch(R, c, q, params, X, y, idx)
        if not r.get("ok"):
            failures.append((bi, r.get("reason"), r.get("log", "")))
            continue
        for k in ("conv1_exact", "conv2_exact", "logits_exact"):
            acc[k] += int(r[k])
        acc["correct"] += r["correct"]
        acc["n"] += r["n"]
        for k in ("conv1", "conv2", "logits"):
            deltas[k] = max(deltas[k], r[k + "_max_delta"])
        cycles.append(int(r["stats"]["cycles"]))
        if bi % 10 == 0 or bi == len(batches) - 1:
            print(f"  batch {bi + 1:3d} of {len(batches)}: "
                  f"conv1 {acc['conv1_exact']:3d} conv2 {acc['conv2_exact']:3d} "
                  f"logits {acc['logits_exact']:3d} exact so far, "
                  f"{acc['correct']}/{acc['n']} classified right")

    if failures:
        for bi, reason, log in failures[:3]:
            print(f"  batch {bi} failed: {reason}")
            print(log[-500:])

    ok_batches = len(cycles)
    all_exact = (acc["conv1_exact"] == ok_batches and acc["conv2_exact"] == ok_batches
                 and acc["logits_exact"] == ok_batches)
    acc_pct = 100.0 * acc["correct"] / acc["n"] if acc["n"] else 0.0

    # the same images through the reference, for the comparison that matters
    ref_pred = R.int_forward(X[te[:n_img]], q, c, params)["logits_fp"].argmax(1)
    ref_acc = 100.0 * float(np.mean(ref_pred == y[te[:n_img]]))

    print(f"\n  batches fully bit exact: {acc['conv1_exact']}/{ok_batches} conv1, "
          f"{acc['conv2_exact']}/{ok_batches} conv2, {acc['logits_exact']}/{ok_batches} logits")
    print(f"  largest delta seen anywhere: conv1 {deltas['conv1']}, conv2 {deltas['conv2']}, "
          f"logits {deltas['logits']}")
    print(f"  RTL accuracy on {acc['n']} held out images: {acc_pct:.2f} percent")
    print(f"  reference on the same images:            {ref_acc:.2f} percent")
    if cycles:
        print(f"  cycles per batch: min {min(cycles):,} max {max(cycles):,} "
              f"mean {sum(cycles) / len(cycles):,.0f}")

    blob = dict(
        claim="rtl", tool="Icarus Verilog",
        network="input, conv1, conv2, dense, output in one run of npu_top",
        images=int(n_img), batches=int(len(batches)),
        bit_exact_every_layer=bool(all_exact and not failures),
        batches_exact=dict(conv1=acc["conv1_exact"], conv2=acc["conv2_exact"],
                           logits=acc["logits_exact"], of=ok_batches),
        max_delta=deltas,
        rtl_accuracy=round(acc_pct, 2), reference_accuracy=round(ref_acc, 2),
        correct=int(acc["correct"]), checked=int(acc["n"]),
        cycles_min=int(min(cycles)) if cycles else None,
        cycles_max=int(max(cycles)) if cycles else None,
        cycles_mean=round(sum(cycles) / len(cycles), 1) if cycles else None,
        failed_batches=len(failures),
        params=[{k: v for k, v in p.items() if k != "bias_q"} for p in params],
    )
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    json.dump(blob, open(os.path.join(ROOT, "reports", "rtl_network.json"), "w"), indent=1)
    print(f"\n  wrote reports/rtl_network.json")
    print(f"  {'EVERY LAYER BIT EXACT ON EVERY IMAGE' if blob['bit_exact_every_layer'] else 'MISMATCH'}")
    return 0 if blob["bit_exact_every_layer"] else 1


def _old_main() -> int:
    import chip.model.net_int_ref as R

    c, q = R.load_model()
    params = R.fixed_params(c)
    X, y, tr, te = R.split()

    # eight held out digits: the first of the evalPick list, fixed so runs repeat
    idx = te[:8]
    x_int = X[idx]
    ref = R.int_forward(x_int, q, c, params)

    workdir = tempfile.mkdtemp(prefix="tessera_net_")
    build_inputs(R, x_int, q, params, workdir)
    res = run_rtl(workdir)

    print("full network in RTL: input, conv1, conv2, dense, output")
    print(f"  images: held out rows {idx.tolist()}, labels {y[idx].tolist()}")
    if not res["ok"]:
        print(f"  could not run: {res['reason']}")
        if res.get("log"):
            print(res["log"])
        return 1

    cmp = compare(res["a_dump"], res["lo_dump"], ref, n=8)
    st = res["stats"]

    print(f"\n  {'layer':10s} {'values':>8s} {'bit exact':>10s} {'max delta':>10s} {'differing':>10s}")
    for name, key, n_key in (("conv1", "conv1", "conv1"), ("conv2", "conv2", "conv2"),
                             ("logits", "logits", "logits")):
        print(f"  {name:10s} {cmp['checked'][n_key]:8d} {str(cmp[key + '_exact']):>10s} "
              f"{cmp[key + '_max_delta']:10d} {cmp[key + '_bad']:10d}")

    acc = 100.0 * np.mean(np.array(cmp["rtl_argmax"]) == y[idx])
    print(f"\n  RTL classifications {cmp['rtl_argmax']}")
    print(f"  reference          {cmp['ref_argmax']}")
    print(f"  true labels        {y[idx].tolist()}")
    print(f"  RTL accuracy on these eight: {acc:.1f} percent")
    print(f"\n  cycles {st['cycles']:,}, tiles {st['tiles']}, "
          f"zero operands {st['zero_ops']:,}")

    all_exact = cmp["conv1_exact"] and cmp["conv2_exact"] and cmp["logits_exact"]
    blob = dict(
        claim="rtl", tool="Icarus Verilog",
        network="input, conv1, conv2, dense, output in one run of npu_top",
        images=idx.tolist(), labels=y[idx].tolist(),
        comparison={k: v for k, v in cmp.items() if not isinstance(v, list)},
        rtl_argmax=cmp["rtl_argmax"], ref_argmax=cmp["ref_argmax"],
        rtl_accuracy=round(float(acc), 2),
        cycles=int(st["cycles"]), tiles=int(st["tiles"]), zero_ops=int(st["zero_ops"]),
        bit_exact_every_layer=bool(all_exact),
        params=[{k: v for k, v in p.items() if k != "bias_q"} for p in params],
    )
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    path = os.path.join(ROOT, "reports", "rtl_network.json")
    json.dump(blob, open(path, "w"), indent=1)
    print(f"\n  wrote reports/rtl_network.json")
    print(f"  {'EVERY LAYER BIT EXACT' if all_exact else 'MISMATCH: see deltas above'}")
    shutil.rmtree(workdir, ignore_errors=True)
    return 0 if all_exact else 1


if __name__ == "__main__":
    raise SystemExit(main())
