#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# run_eda.sh -- the whole software-only AI + VLSI proof chain for this repo.
#
#   ./chip/tools/run_eda.sh sim      simulate the systolic array against a
#                                    golden model computed at run time
#   ./chip/tools/run_eda.sh synth    yosys: generic cells and logic depth
#   ./chip/tools/run_eda.sh area     yosys + sky130: real cells and um^2
#   ./chip/tools/run_eda.sh all      all three
#
# No hardware, no board, no vendor licence. Every number printed here is
# produced on the spot by the tools, never typed in by hand.
# -----------------------------------------------------------------------------
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CHIP="$ROOT/chip"
EDA="$ROOT/.eda"
RTL="$CHIP/rtl"
LIB="$EDA/sky130_fd_sc_hd__tt_025C_1v80.lib"
OUT="$EDA/out"
STEP="${1:-all}"

[ -x "$EDA/oss-cad-suite/bin/yosys" ] || "$CHIP/tools/get_eda.sh" >/dev/null
mkdir -p "$OUT"
# shellcheck disable=SC1091
source "$EDA/oss-cad-suite/environment"

run_sim() {
    echo "== simulation: systolic array vs run-time golden =="
    iverilog -g2012 -o "$OUT/tb.vvp" \
        "$RTL/mac_pe.v" "$RTL/systolic_array.v" "$CHIP/tb/tb_systolic_array.v"
    vvp "$OUT/tb.vvp" | tail -4
    echo
    echo "== elaboration: every RTL file through the full top =="
    iverilog -g2012 -o "$OUT/npu.vvp" -s npu_top "$RTL"/*.v
    echo "npu_top elaborates clean (netlist $(du -h "$OUT/npu.vvp" | cut -f1))"
}

run_synth() {
    echo "== synthesis: generic gates =="
    yosys -q -l "$OUT/synth.log" -p "
        read_verilog -sv $RTL/*.v;
        synth -top npu_top -flatten;
        stat;
        ltp -noff" 2>&1 | grep -iE "^error" || true
    awk '/Printing statistics/,0' "$OUT/synth.log" \
        | grep -E "Number of (cells|wire bits)" | sed 's/^ *//'
    grep -i "longest topological path" "$OUT/synth.log" | sed 's/^ *//'
    echo
}

run_area() {
    echo "== synthesis: sky130 standard cells =="
    yosys -q -l "$OUT/area.log" -p "
        read_liberty -lib $LIB;
        read_verilog -sv $RTL/*.v;
        synth -top npu_top -flatten;
        dfflibmap -liberty $LIB;
        abc -liberty $LIB;
        opt_clean;
        stat -json" 2>&1 | grep -iE "^error" || true
    python3 "$CHIP/tools/eda_area.py" "$OUT/area.log" "$LIB"
}

case "$STEP" in
    sim)   run_sim ;;
    synth) run_synth ;;
    area)  run_area ;;
    all)   run_sim; run_synth; run_area ;;
    *)     echo "usage: $0 {sim|synth|area|all}"; exit 2 ;;
esac
