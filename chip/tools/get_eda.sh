#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# get_eda.sh -- install a complete open-source RTL toolchain with no root.
#
# OSS CAD Suite is one tarball that carries yosys, iverilog, verilator, ghdl and
# nextpnr. It unpacks to about 2.1 GB, which is far too large to keep in this
# repo, so it lands in .eda/ and is ignored by git. Re-running this script is
# cheap and idempotent: if the suite is already there it does nothing.
#
#   ./chip/tools/get_eda.sh
#
# Everything here is public, licence free for this use, and needs no account.
# -----------------------------------------------------------------------------
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
EDA="$ROOT/.eda"
TAG="${OSS_CAD_TAG:-2026-12-26}"          # pin, so results are repeatable
SUITE="$EDA/oss-cad-suite"

mkdir -p "$EDA"

if [ -x "$SUITE/bin/yosys" ]; then
    echo "toolchain present: $("$SUITE/bin/yosys" -V 2>/dev/null | head -1)"
else
    echo "fetching OSS CAD Suite $TAG (682 MB, one time)"
    curl -sL -o "$EDA/suite.tgz" \
        "https://github.com/YosysHQ/oss-cad-suite-build/releases/download/$TAG/oss-cad-suite-linux-x64-$(echo "$TAG" | tr -d '-').tgz"
    echo "unpacking (2.1 GB, about 75 s)"
    tar xzf "$EDA/suite.tgz" -C "$EDA"
    rm -f "$EDA/suite.tgz"
fi

# sky130 liberty: needed for area in um^2 and for dfflibmap. The skywater repo
# publishes these only as .lib.json, so take the plain copy OpenROAD ships.
LIB="$EDA/sky130_fd_sc_hd__tt_025C_1v80.lib"
if [ ! -s "$LIB" ]; then
    echo "fetching sky130 liberty (12.8 MB)"
    curl -sL -o "$LIB" \
        "https://raw.githubusercontent.com/The-OpenROAD-Project/OpenROAD-flow-scripts/master/flow/platforms/sky130hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib"
fi

# --------------------------------------------------------------------------
# Finer nodes. nangate45 is a plain single liberty file. ASAP7 ships five
# 7z archives that have to be merged, see build_asap7_lib.py.
# --------------------------------------------------------------------------
NANGATE="$EDA/NangateOpenCellLibrary_typical.lib"
if [ ! -s "$NANGATE" ]; then
    echo "fetching nangate45 liberty (6.4 MB)"
    curl -sL -o "$NANGATE" \
        "https://raw.githubusercontent.com/The-OpenROAD-Project/OpenROAD-flow-scripts/master/flow/platforms/nangate45/lib/NangateOpenCellLibrary_typical.lib"
fi

ASAP7_DIR="$EDA/asap7"
ASAP7_LIB="$EDA/asap7_rvt_tt.lib"
if [ ! -s "$ASAP7_LIB" ]; then
    mkdir -p "$ASAP7_DIR"
    A7="https://raw.githubusercontent.com/The-OpenROAD-Project/asap7sc7p5t_28/master/LIB/NLDM"
    for g in AO_RVT_TT_nldm_211120 INVBUF_RVT_TT_nldm_220122 OA_RVT_TT_nldm_211120 \
             SEQ_RVT_TT_nldm_220123 SIMPLE_RVT_TT_nldm_211120; do
        [ -s "$ASAP7_DIR/$g.lib.7z" ] || curl -sL -o "$ASAP7_DIR/$g.lib.7z" "https://raw.githubusercontent.com/The-OpenROAD-Project/asap7sc7p5t_28/master/LIB/NLDM/asap7sc7p5t_$g.lib.7z"
    done
    python3 -c "import py7zr" 2>/dev/null || {
        echo "installing py7zr into .eda/pylib (ASAP7 archives are 7z)"
        python3 -m pip install --quiet --target "$EDA/pylib" py7zr
    }
    PYTHONPATH="$EDA/pylib${PYTHONPATH:+:$PYTHONPATH}" \
        python3 "$ROOT/chip/tools/build_asap7_lib.py" "$ASAP7_DIR" "$ASAP7_LIB"
fi

echo
echo "sourcing the toolchain into this shell:"
# shellcheck disable=SC1091
source "$SUITE/environment"
for t in yosys iverilog verilator; do
    printf "  %-10s " "$t"
    "$SUITE/bin/$t" -V 2>&1 | head -1 || "$SUITE/bin/$t" --version | head -1
done
