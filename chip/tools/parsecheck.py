#!/usr/bin/env python3
"""Grammar-level check of Verilog sources (no simulator required)."""
import sys
import pyverilog.vparser.parser as vp

fails = 0
for f in sys.argv[1:]:
    src = open(f).read().replace('`timescale 1ns / 1ps', '')
    try:
        vp.VerilogParser(debug=False).parse(src)
        print('parse OK :', f)
    except Exception as e:
        print('parse FAIL:', f, e)
        fails += 1
sys.exit(1 if fails else 0)
