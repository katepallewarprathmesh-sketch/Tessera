#!/usr/bin/env python3
"""Check the Python port of the pad against the real page, stroke for stroke."""
import random, sys
import numpy as np
sys.path.insert(0, 'model')
import ink_pipeline as IP
from playwright.sync_api import sync_playwright

CH = "/opt/playwright/browsers/chromium-1247/chrome-linux64/chrome"

def make_cases(n=60, seed=4):
    rng = random.Random(seed)
    cases = []
    for _ in range(n):
        strokes = []
        for _s in range(rng.randint(1, 3)):
            x, y = rng.uniform(3, 28), rng.uniform(3, 28)
            st = [(x, y)]
            for _p in range(rng.randint(1, 5)):
                x = min(30, max(1, x + rng.uniform(-9, 9)))
                y = min(30, max(1, y + rng.uniform(-9, 9)))
                st.append((x, y))
            strokes.append(st)
        cases.append((strokes, rng.choice([1, 2, 3])))
    return cases


cases = make_cases()
with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=CH, args=["--no-sandbox"])
    p = b.new_context(viewport={"width": 1200, "height": 800}).new_page()
    p.goto("file:///home/user/npu-1.html", wait_until="load"); p.wait_for_timeout(900)
    bad = 0
    for i, (strokes, brush) in enumerate(cases):
        got = p.evaluate("""(arg) => {
            const A = window.__NPU, brush = arg[1];
            const st = arg[0].map(s => s.map(p => ({x: p[0], y: p[1]})));
            return Array.from(A.pipeline(st, brush).px);
        }""", [[[list(pt) for pt in st] for st in strokes], brush])
        mine = IP.render(strokes, brush).tolist()
        if got != mine:
            bad += 1
            if bad <= 3:
                print(f"  mismatch case {i} brush {brush}")
                print("   page  :", got)
                print("   python:", mine)
    print(f"cases tested {len(cases)}, mismatches {bad}")
    b.close()
sys.exit(1 if bad else 0)
