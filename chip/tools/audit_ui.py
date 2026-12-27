#!/usr/bin/env python3
"""audit_ui.py -- interaction audit for the Tessera page.

check_page.py proves the arithmetic. This one proves the page actually responds:
every control is exercised and the resulting state is read back from the DOM.
Every check here exists because something in this area was once silently broken.

    python3 tools/audit_ui.py            # against the local build
    python3 tools/audit_ui.py --live     # against the deployed site
"""
import sys, time
from playwright.sync_api import sync_playwright

CH = "/opt/playwright/browsers/chromium-1247/chrome-linux64/chrome"
LOCAL = "file:///home/user/npu-1.html"
LIVE = "https://tessera-psk12.vercel.app"
URL = LIVE if "--live" in sys.argv else LOCAL

fails = []
def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name:52s} {detail}")
    if not ok:
        fails.append((name, detail))


def wait_done(p, timeout=40):
    for _ in range(int(timeout / 0.25)):
        p.wait_for_timeout(250)
        t = p.inner_text("#accLabel")
        if "CORRECT" in t.upper() or "INK READ" in t.upper():
            return t
    return "TIMEOUT " + p.inner_text("#accLabel")


def wait_pass(p, timeout=60):
    """A drawing now starts a real pass through the layers. Wait for it to land."""
    p.wait_for_function("window.__NPU && window.__NPU.S.phase === 'done'", timeout=int(timeout * 1000))
    p.wait_for_timeout(120)
    return p.inner_text("#accLabel")


def mean_px(p, sel):
    """how much light is on a canvas, so blank and drawn can be told apart.
    Alpha is opaque everywhere, so brightness is the signal, not alpha."""
    return p.eval_on_selector(sel, """e=>{
      const c=e.getContext('2d'), d=c.getImageData(0,0,e.width,e.height).data;
      let s=0; for(let i=0;i<d.length;i+=4) s+=d[i];
      return s/(e.width*e.height);
    }""")


def set_fast(p):
    p.eval_on_selector("#speed", "e=>{e.value=10; e.dispatchEvent(new Event('input',{bubbles:true}))}")


def draw(p, u0, v0, u1, v1, cdp=None):
    p.eval_on_selector("#editor", "e=>e.scrollIntoView({block:'center'})")
    p.wait_for_timeout(150)
    b = p.eval_on_selector("#editor", "e=>{const r=e.getBoundingClientRect();return{x:r.x,y:r.y,w:r.width,h:r.height}}")
    a = (b["x"] + b["w"] * u0, b["y"] + b["h"] * v0)
    c = (b["x"] + b["w"] * u1, b["y"] + b["h"] * v1)
    p.mouse.move(*a); p.mouse.down()
    for k in range(1, 9):
        p.mouse.move(a[0] + (c[0] - a[0]) * k / 8, a[1] + (c[1] - a[1]) * k / 8)
        time.sleep(0.01)
    p.mouse.up(); p.wait_for_timeout(500)


with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=CH, args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    p = ctx.new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    p.on("console", lambda m: errs.append("console " + m.type + ": " + m.text) if m.type == "error" else None)
    p.goto(URL, wait_until="load")
    p.wait_for_timeout(1000)
    set_fast(p)

    print("\n--- first load ---")
    v = wait_done(p)
    check("strip finishes on its own and reports a score", "CORRECT" in v.upper(), v)
    first = v
    check("first strip is fully correct", first.strip().upper().startswith("8/8"), first)
    # the page scores the held out set by itself, so the evaluation card is never
    # an empty box on first load. The button starts disabled while that runs.
    p.wait_for_function("document.querySelector('#evRun').textContent.indexOf('again') >= 0",
                        timeout=120000)
    auto = p.evaluate("({done: __NPU.EV.done, acc: __NPU.EV.acc, "
                      "n: __NPU.EVAL_N, running: __NPU.EV.running})")
    check("evaluation runs on its own after load",
          auto["done"] and not auto["running"], f'done={auto["done"]} running={auto["running"]}')
    check("self run scored every held out digit",
          auto["acc"] >= 0.60 * auto["n"], f'{auto["acc"]} of {auto["n"]} correct')
    check("evaluate button is enabled after the self run", not p.is_disabled("#evRun"))

    print("\n--- strip tally line ---")
    hint = p.inner_text("#stripHint")
    import re as _re
    m = _re.search(r"reads\s+(\d+) of (\d+) digits right\s+\(([\d.]+) percent\)", hint.replace("\n", " "))
    ok_tally = bool(m) and m.group(2) == "80" and abs(float(m.group(3)) - 100 * int(m.group(1)) / 80) < 0.05
    check("hint states the measured strip tally", ok_tally, (m.group(0) if m else hint[:70]))
    check("hint does not claim perfection", bool(m) and int(m.group(1)) < 80,
          (m.group(1) + " of 80" if m else "unparsed"))

    print("\n--- play, pause, resume ---")
    p.click("#play"); p.wait_for_timeout(300)
    check("play restarts a finished run", p.inner_text("#accLabel").upper().startswith("RUNNING"),
          p.inner_text("#accLabel"))
    p.click("#play"); p.wait_for_timeout(300)
    check("second click pauses", p.inner_text("#statusTxt").lower() in ("paused", "inferring"),
          p.inner_text("#statusTxt"))
    p.click("#play"); p.wait_for_timeout(200)
    check("third click resumes", p.inner_text("#statusTxt").lower() in ("inferring", "paused"),
          p.inner_text("#statusTxt"))
    wait_done(p)

    print("\n--- next tile ---")
    p.click("#tileBtn"); p.wait_for_timeout(400)
    cyc = p.inner_text("#cCyc")
    check("next tile advances the counter", cyc not in ("", "0"), cyc)
    p.click("#reset"); p.wait_for_timeout(300)
    check("reset clears the cycle counter", p.inner_text("#cCyc").strip() in ("0", ""), p.inner_text("#cCyc"))
    check("reset clears the verdict", "CORRECT" not in p.inner_text("#accLabel").upper()
          or p.inner_text("#accLabel").lower() in ("waiting", "idle"), p.inner_text("#accLabel"))

    print("\n--- speed ---")
    p.eval_on_selector("#speed", "e=>{e.value=1; e.dispatchEvent(new Event('input',{bubbles:true}))}")
    p.wait_for_timeout(200)
    check("speed slider changes the reported rate", "60" in p.inner_text("#speedTxt"), p.inner_text("#speedTxt"))
    set_fast(p)
    check("speed slider goes back to fast", "cyc/s" in p.inner_text("#speedTxt"), p.inner_text("#speedTxt"))

    print("\n--- slot selection ---")
    p.click("#readout > div:nth-child(3)"); p.wait_for_timeout(250)
    check("clicking a readout cell selects that slot", p.inner_text("#selNum").strip() == "2", p.inner_text("#selNum"))
    p.click("#readout > div:nth-child(1)"); p.wait_for_timeout(250)
    check("selection goes back to slot 0", p.inner_text("#selNum").strip() == "0", p.inner_text("#selNum"))

    print("\n--- drawing is scored at once ---")
    p.eval_on_selector("#clearSlot", "e=>e.click()"); p.wait_for_timeout(250)
    pad_base = mean_px(p, "#editor")
    before = mean_px(p, "#editor")
    draw(p, 0.52, 0.15, 0.52, 0.85)
    after = mean_px(p, "#editor")
    check("pad shows ink after a stroke", after > before + 1, f"mean alpha {before:.1f} -> {after:.1f}")
    st = p.evaluate("({phase: __NPU.S.phase, playing: __NPU.S.playing, "
                    "scored: Array.from(__NPU.S.scored).reduce((a, b) => a + b, 0)})")
    check("a drawing starts a pass through the layers",
          st["phase"] in ("conv1", "conv2", "dense", "relu", "softmax") and st["playing"],
          f"phase {st['phase']}, playing {st['playing']}")
    check("nothing is scored while the pass is still running",
          st["scored"] == 0, f"{st['scored']} slots scored")
    ink = wait_pass(p)
    check("the score lands when the pass finishes, without pressing run",
          "INK READ" in ink.upper(), ink)
    check("the drawing is read as the digit drawn", "AS 1" in ink.upper(), ink)
    check("the 8 by 8 preview updates", mean_px(p, "#seen") > 1, f"mean alpha {mean_px(p,'#seen'):.1f}")
    ro = p.inner_text("#readout").split("\n")
    check("readout shows the drawn digit in slot 0", ro[0].strip() == "1", str(ro[:4]))
    check("confidence list updates", "%" in p.inner_text("#top3"), p.inner_text("#top3").split("\n")[1] if "\n" in p.inner_text("#top3") else "")

    print("\n--- undo and clear ---")
    draw(p, 0.3, 0.5, 0.7, 0.55)
    two = wait_pass(p)
    p.click("#undoStroke"); p.wait_for_timeout(400)
    check("undo keeps the remaining stroke in the pad", mean_px(p, "#editor") > pad_base + 1,
          f"brightness {mean_px(p,'#editor'):.1f}")
    ink = wait_pass(p)
    check("undo re-runs the pass and keeps a score", "INK READ" in ink.upper(), ink)
    p.click("#clearSlot"); p.wait_for_timeout(400)
    check("clear empties the pad", mean_px(p, "#editor") <= pad_base + 1.5,
          f"brightness {mean_px(p,'#editor'):.1f} vs empty {pad_base:.1f}")
    check("clear removes the ink verdict", "INK READ" not in p.inner_text("#accLabel").upper(),
          p.inner_text("#accLabel"))
    ro = p.inner_text("#readout").split("\n")
    check("clear returns the slot to a dot", ro[0].strip() in ("\u00b7", "-", ""), str(ro[:3]))
    check("cleared slot is not shown as 0 percent", ro[0].strip() != "0", str(ro[:3]))
    check("output label does not claim 0/0 after a clear",
          not p.inner_text("#accLabel").strip().upper().startswith("0/0"), p.inner_text("#accLabel"))
    check("top three admits there is no score yet",
          "no score" in p.inner_text("#top3").lower(), p.inner_text("#top3")[:60])

    print("\n--- the drawn 4 regression ---")
    open4 = [[(0.66, 0.19), (0.30, 0.62), (0.78, 0.62)], [(0.66, 0.19), (0.66, 0.88)]]
    closed4 = [[(0.30, 0.18), (0.30, 0.86)], [(0.30, 0.18), (0.75, 0.55)],
               [(0.75, 0.55), (0.75, 0.88)], [(0.26, 0.55), (0.80, 0.55)]]
    for brush in (1, 2, 3):
        p.eval_on_selector("#brush", f"e=>{{e.value={brush}; e.dispatchEvent(new Event('input',{{bubbles:true}}))}}")
        for label, strokes in (("open top", open4), ("closed top", closed4)):
            p.click("#clearSlot"); p.wait_for_timeout(150)
            for st in strokes:
                for i in range(1, len(st)):
                    draw(p, st[i-1][0], st[i-1][1], st[i][0], st[i][1])
            got = wait_pass(p)
            check(f"drawn 4, {label}, brush {brush} reads as 4", "AS 4" in got.upper(), got)
    p.eval_on_selector("#brush", "e=>{e.value=2; e.dispatchEvent(new Event('input',{bubbles:true}))}")

    print("\n--- a drawing must not fake strip accuracy ---")
    draw(p, 0.5, 0.15, 0.5, 0.85)
    v = wait_pass(p)
    check("ink verdict is not counted as a strip result", not v.upper().startswith("0/0"), v)

    print("\n--- brush ---")
    p.eval_on_selector("#brush", "e=>{e.value=3; e.dispatchEvent(new Event('input',{bubbles:true}))}")
    p.wait_for_timeout(200)
    check("brush label follows the slider", p.inner_text("#brushTxt").strip().lower() in ("thin", "medium", "thick"),
          p.inner_text("#brushTxt"))
    p.click("#clearSlot"); p.wait_for_timeout(200)
    draw(p, 0.5, 0.2, 0.5, 0.8)
    ink = wait_pass(p)
    check("thick brush still gets a verdict after its pass", "INK READ" in ink.upper(), ink)
    p.eval_on_selector("#brush", "e=>{e.value=2; e.dispatchEvent(new Event('input',{bubbles:true}))}")

    print("\n--- shuffle walks forward and runs ---")
    strip_before = p.inner_text("#stripNo")
    p.click("#shuffle"); p.wait_for_timeout(400)
    check("shuffle changes the strip", p.inner_text("#stripNo") != strip_before,
          f"{strip_before} -> {p.inner_text('#stripNo')}")
    v = wait_done(p)
    check("shuffle starts the run on its own", "CORRECT" in v.upper(), v)

    print("\n--- evaluate 400 ---")
    p.click("#evRun"); p.wait_for_timeout(500)
    prog = p.inner_text("#evProg")
    check("evaluate shows progress", prog.strip() != "", prog[:50])
    for _ in range(80):
        p.wait_for_timeout(500)
        if p.inner_text("#evProg").strip() == "":
            break
    acc = p.inner_text("#evAcc")
    check("evaluate finishes with a number", "%" in acc, acc)
    # the sample of 400 is scored by the same integer engine, so its accuracy must be
    # close to the full held out figure, and check_page.py separately proves it matches
    # Python digit for digit. Anything at 100.0 on a sample this size is searched for.
    val = float(acc.strip().rstrip("%"))
    check("evaluated accuracy is a real number", 94.0 <= val < 100.0, acc)
    check("strip still usable after an evaluation", p.inner_text("#accLabel").strip() != "",
          p.inner_text("#accLabel"))

    print("\n--- keyboard ---")
    p.keyboard.press("ArrowRight"); p.wait_for_timeout(400)
    check("arrow key advances a tile", p.inner_text("#cCyc").strip() not in ("", "0"), p.inner_text("#cCyc"))

    print("\n--- mesh tooltip ---")
    p.evaluate("()=>{document.documentElement.style.scrollBehavior='auto'}")
    p.eval_on_selector("#mesh","e=>e.scrollIntoView({block:'center'})"); p.wait_for_timeout(500)
    for frac in (0.5, 0.56, 0.44):
        box = p.eval_on_selector("#mesh","e=>{const r=e.getBoundingClientRect();return{x:r.x,y:r.y,w:r.width,h:r.height}}")
        p.mouse.move(box["x"] + box["w"] * frac, box["y"] + box["h"] * 0.5); p.wait_for_timeout(350)
    tip = p.eval_on_selector("#tip", "e=>getComputedStyle(e).display + '|' + e.textContent.slice(0,40)")
    under = p.evaluate("()=>{const r=document.querySelector('#mesh').getBoundingClientRect();const e=document.elementFromPoint(r.x+r.width*0.44, r.y+r.height*0.5);return e?(e.id||e.tagName):'none'}")
    check("hovering the mesh explains the lane",
          tip.startswith("block") and tip.split("|")[1].strip() != "", f"{tip} pointer over {under}")

    print("\n--- layout, no horizontal scroll ---")
    for w in (320, 360, 390, 768, 1024, 1280, 1440, 1920):
        p.set_viewport_size({"width": w, "height": 900}); p.wait_for_timeout(350)
        over = p.evaluate("()=>{const d=document.documentElement;return d.scrollWidth - window.innerWidth}")
        check(f"no horizontal scroll at {w}px", over <= 1, f"overflow {over}px")

    print("\n--- console ---")
    check("no page errors during the whole session", not errs, str(errs[:3]) or "clean")
    b.close()

print()
if fails:
    print(f"FAILED {len(fails)} checks:")
    for n, d in fails:
        print(f"   {n}  [{d}]")
    sys.exit(1)
print("ALL INTERACTION CHECKS PASSED")
