/* =========================================================================== motion.js
   The two moving pictures on the demo page, drawn rather than filmed.

   Both are pure functions of time: render(kind, ctx, w, h, t) puts the frame at time t
   on a canvas and touches nothing else. That is what lets the same code drive the page
   and the encoder -- tools/make_video.py loads this file, steps t one frame at a time
   and writes the mp4, so the file and the page are the same picture rather than two
   takes of it. It also removes the thing a <video> cannot avoid: there is no decoder,
   no buffering, no poster frame and no play button, the type is rasterised at the
   device's own pixel ratio, and every frame differs from the one before it.

   House rules, kept from the pages around it:
     * every number drawn here is already published with a tier on silicon.html or
       genesis.html. The film introduces nothing; it repeats.
     * no adjective a bench did not produce. The last card says so out loud.
     * prefers-reduced-motion gets one composed still, not a blank rectangle.
   ================================================================================ */
(function (root) {
  'use strict';

  var C = {
    bg: '#100a07', ink: '#f7f2e9', dim: '#b6a89a', dim2: '#82756a',
    acc: '#e39443', gold: '#d97706', warm: '#ffe9cf',
    w: '#5cc8e8', conv: '#93b9ea', out: '#bda6f2', ok: '#93d9a8', bad: '#e57366'
  };
  var MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace';
  var SANS = 'Inter, "Helvetica Neue", Helvetica, Arial, sans-serif';

  var FILM = 40.0;                 // the film's wall clock, seconds
  /* The beat sheet below is written on a 24-second clock, beat for beat, and it stays that
     way: the cut runs the same sheet at double speed, so this is the same film, half the
     wall clock, same order, same edit points. Changing FILM alone changes nothing else. */
  var STORY = 40.0;                // the clock the beats are written on, seconds
  var HERO = 7.5;                  // one loop of the header machine, seconds
  var W = 1920, H = 1080;          // the film's design frame

  /* ------------------------------------------------------------------ helpers */

  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function c01(x) { return clamp(x, 0, 1); }
  function win(t, a, b) { return a === b ? (t >= b ? 1 : 0) : c01((t - a) / (b - a)); }
  function mix(a, b, x) { return a + (b - a) * x; }
  function easeOut(x) { x = c01(x); return 1 - Math.pow(1 - x, 3); }
  function easeOutQuint(x) { x = c01(x); return 1 - Math.pow(1 - x, 5); }
  function easeInOut(x) { x = c01(x); return x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; }
  /* faded in over [a,b], out over [c,d] */
  function env(t, a, b, c, d) { return Math.min(win(t, a, b), 1 - win(t, c, d)); }

  function a(hex, alpha) {
    var n = parseInt(hex.slice(1), 16);
    return 'rgba(' + (n >> 16 & 255) + ',' + (n >> 8 & 255) + ',' + (n & 255) + ',' + alpha + ')';
  }
  function fmt(n) { return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }

  function setFont(ctx, size, weight, fam, tracking) {
    ctx.font = weight + ' ' + size + 'px ' + fam;
    try { ctx.letterSpacing = (tracking || 0) + 'px'; } catch (e) { /* no tracking, then */ }
  }
  function text(ctx, s, x, y, o) {
    o = o || {};
    var alpha = o.alpha === undefined ? 1 : o.alpha;
    if (alpha <= .002) return 0;
    ctx.save();
    ctx.globalAlpha = clamp(alpha, 0, 1);
    ctx.fillStyle = o.color || C.ink;
    setFont(ctx, o.size || 20, o.weight || 400, o.font || SANS, o.track || 0);
    ctx.textAlign = o.align || 'left';
    ctx.textBaseline = o.baseline || 'alphabetic';
    ctx.fillText(s, x, y);
    var m = ctx.measureText(s).width;
    ctx.restore();
    return m;
  }
  /* the mono voice every note on the site uses: small, uppercase, tracked out */
  function label(ctx, s, x, y, size, color, alpha, track, align) {
    /* A floor, not a suggestion. These are drawn on a 1920 px frame and shown at 1320 or less,
       so a 13 px label lands at 9 px on a laptop and 3 px on a phone: the reviewer's complaint
       was exactly this, and it was mine to measure, not theirs to work around. */
    size = Math.max(size, 22);
    return text(ctx, s, x, y, {
      size: size, weight: 400, font: MONO, color: color, alpha: alpha,
      track: track === undefined ? size * .15 : track, align: align || 'left'
    });
  }
  function rule(ctx, x1, x2, y, color, alpha, width) {
    if (alpha <= .002) return;
    ctx.save();
    ctx.globalAlpha = clamp(alpha, 0, 1); ctx.strokeStyle = color; ctx.lineWidth = width || 1;
    ctx.beginPath(); ctx.moveTo(x1, y + .5); ctx.lineTo(x2, y + .5); ctx.stroke();
    ctx.restore();
  }
  function vrule(ctx, x, y1, y2, color, alpha) {
    if (alpha <= .002) return;
    ctx.save();
    ctx.globalAlpha = clamp(alpha, 0, 1); ctx.strokeStyle = color; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x + .5, y1); ctx.lineTo(x + .5, y2); ctx.stroke();
    ctx.restore();
  }
  /* a wipe reveal: fn draws inside a horizontal clip that opens left to right */
  function wiped(ctx, x, y, width, height, progress, fn) {
    if (progress <= .002) return;
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, y, width * c01(progress), height);
    ctx.clip();
    fn();
    ctx.restore();
  }
  /* one line of display type, each character settling into place a beat after the last */
  function settle(ctx, s, x, y, o) {
    o = o || {};
    var size = o.size || 40, weight = o.weight || 500, track = o.track || 0;
    var stagger = o.stagger === undefined ? .035 : o.stagger;
    var dur = o.dur || .5;
    var rise = o.rise === undefined ? size * .28 : o.rise;
    ctx.save();
    setFont(ctx, size, weight, o.font || SANS, track);
    ctx.textAlign = o.align || 'left';
    var total = ctx.measureText(s).width;
    var startX = o.align === 'center' ? x - total / 2 : o.align === 'right' ? x - total : x;
    ctx.restore();
    var cursor = 0;
    for (var i = 0; i < s.length; i++) {
      var ch = s[i];
      ctx.save();
      setFont(ctx, size, weight, o.font || SANS, track);
      ctx.textAlign = 'left';
      var cw = ctx.measureText(ch).width;
      var st = o.at + i * stagger;
      var p = easeOutQuint(win(o.t, st, st + dur));
      if (ch !== ' ' && p > .002) {
        ctx.globalAlpha = clamp(p, 0, 1) * (o.alpha === undefined ? 1 : o.alpha);
        ctx.fillStyle = o.color || C.ink;
        ctx.fillText(ch, startX + cursor, y + (1 - p) * rise);
      }
      cursor += cw;
      ctx.restore();
    }
    return total;
  }

  /* grain: a tile built once, offset every frame. It is what stops a held beat from
     reading as a paused video -- no two frames are identical even when little moves. */
  var grainTile = null;
  function grain(ctx, w, h, t, alpha) {
    if (!grainTile) {
      var n = 128, cv = document.createElement('canvas');
      cv.width = cv.height = n;
      var g = cv.getContext('2d'), img = g.createImageData(n, n), d = img.data;
      var seed = 12345;                       // a fixed seed: the grain is part of the film
      function rnd() { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; }
      for (var i = 0; i < d.length; i += 4) {
        var v = 170 + (rnd() * 85 | 0);
        d[i] = d[i + 1] = d[i + 2] = v;
        d[i + 3] = (rnd() * 80) | 0;
      }
      g.putImageData(img, 0, 0);
      grainTile = cv;
    }
    var pat = ctx.createPattern(grainTile, 'repeat');
    if (!pat) return;
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.globalCompositeOperation = 'overlay';
    ctx.translate(-((t * 89) % 128), -((t * 57) % 128));
    ctx.fillStyle = pat;
    ctx.fillRect(0, 0, w + 128, h + 128);
    ctx.restore();
  }

  /* the ground both pictures stand on: warm vignette, a dot grid drifting very slowly */
  function ground(ctx, w, h, t, unit) {
    var g = ctx.createLinearGradient(0, 0, w * .7, h);
    g.addColorStop(0, '#150d08'); g.addColorStop(.55, C.bg); g.addColorStop(1, '#0c0705');
    ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);

    var v = ctx.createRadialGradient(w * .2, -h * .3, 0, w * .2, -h * .3, h * 1.3);
    v.addColorStop(0, a('#3d2515', .5)); v.addColorStop(1, a('#3d2515', 0));
    ctx.fillStyle = v; ctx.fillRect(0, 0, w, h);

    var step = 46 * unit;
    var dx = (t * 13) % step, dy = (t * 6.5) % step;
    ctx.save();
    ctx.fillStyle = a(C.ink, .07);
    for (var x = -step; x < w + step; x += step) {
      for (var y = -step; y < h + step; y += step) {
        ctx.fillRect(x + dx, y + dy, 1.5 * unit, 1.5 * unit);
      }
    }
    ctx.restore();
  }

  /* ============================================================= the header machine
     An 8 by 8 mesh with a wavefront running through it. The picture argues what the page
     argues: work moves one diagonal at a time, so the array is never idle and never full.
     Loops every HERO seconds, because the wavefront is periodic the way the hardware is. */

  var MN = 8;
  function machine(ctx, w, h, t) {
    var p = (t % HERO) / HERO;
    var unit = Math.max(.6, Math.min(1.5, w / 1600));

    ctx.clearRect(0, 0, w, h);
    ground(ctx, w, h, t, unit);

    var gw = Math.min(w * .52, h * .94);
    var cell = gw / MN * .90;
    var gap = cell * .17;
    var step = cell + gap;
    gw = MN * step - gap;
    var gx = (w - gw) / 2;
    var gy = (h - gw) / 2 + Math.sin(t * .42) * h * .015;

    /* two crests per loop: one diagonal is a wave, two is a pipeline, which is what the
       hardware is -- the next wavefront is already loading while this one finishes */
    /* the crests wrap at the far edge, where the gaussian has already faded to nothing,
       so the wavefront is a pipeline with no dead moment in the loop */
    var free = [[], []];
    for (var q2 = 0; q2 < 2; q2++) free[q2] = ((p * 2 + q2 * .5) % 1) * 1.3 - .15;

    /* the buses: rows in, columns out, running past the frame so the array reads as part
       of a larger machine rather than a diagram floating in space */
    ctx.save();
    for (var i = 0; i < MN; i++) {
      ctx.strokeStyle = a(C.ink, .045); ctx.lineWidth = 1;
      var yy = gy + i * step + cell / 2;
      var xx = gx + i * step + cell / 2;
      ctx.beginPath(); ctx.moveTo(0, yy); ctx.lineTo(w, yy); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(xx, 0); ctx.lineTo(xx, h); ctx.stroke();
    }

    /* the crests, continued past the array: the diagonal does not stop at the edge */
    for (var q3 = 0; q3 < 2; q3++) {
      var fr = free[q3] * 14 - 7;
      if (fr < -4 || fr > 18) continue;
      ctx.strokeStyle = a(C.acc, .10); ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(gx + (fr + 7) * step / 1 - w, gy + (-fr - 7) * step + w * 0);
      ctx.lineTo(gx + (fr + 7) * step + w, gy + (-fr - 7) * step);
      ctx.stroke();
    }
    ctx.restore();

    for (var r = 0; r < MN; r++) {
      for (var c = 0; c < MN; c++) {
        var cx = gx + c * step, cy = gy + r * step;
        var d = (r + c) / (2 * (MN - 1));
        var near = 0;
        for (var q = 0; q < 2; q++) near = Math.max(near, Math.exp(-Math.pow((d - free[q]) / .075, 2)));
        var trail = 0;
        for (var q1 = 0; q1 < 2; q1++) if (d < free[q1]) trail = Math.max(trail, Math.exp(-(free[q1] - d) / .6));
        var lit = clamp(near * 1.05 + trail * .26 + .10, 0, 1);

        ctx.fillStyle = a('#0b0705', .5);
        ctx.fillRect(cx, cy, cell, cell);

        if (near > .05) {
          ctx.fillStyle = a(C.acc, .09 * near);
          ctx.fillRect(cx - gap, cy - gap, cell + gap * 2, cell + gap * 2);
        }
        ctx.fillStyle = a(C.acc, .05 + lit * .58);
        ctx.fillRect(cx, cy, cell, cell);
        ctx.strokeStyle = near > .05 ? a(C.warm, .16 + lit * .68) : a(C.ink, .1 + lit * .2);
        ctx.lineWidth = 1;
        ctx.strokeRect(cx + .5, cy + .5, cell - 1, cell - 1);

        if (near > .4) {
          var qq = (near - .4) / .6;
          ctx.fillStyle = a('#fff4e2', .8 * qq);
          ctx.fillRect(cx + cell * .5 - 2.5 * qq, cy + cell * .5 - 2.5 * qq, 5 * qq, 5 * qq);
        }
      }
    }

    /* operands running down every row and results coming up every column: the traffic
       spans the whole band, so the machine continues past the array's own edges */
    for (var k = 0; k < MN; k++) {
      var rowY = gy + k * step + cell * .5;
      var colX = gx + k * step + cell * .5;

      var lp = ((t * .26) + k * .041) % 1;
      var lx = lp * w;
      var lg = ctx.createLinearGradient(lx - 90, 0, lx + 90, 0);
      lg.addColorStop(0, a(C.w, 0)); lg.addColorStop(.5, a(C.w, .34)); lg.addColorStop(1, a(C.w, 0));
      ctx.fillStyle = lg;
      ctx.fillRect(lx - 90, rowY - .5, 180, 1);

      var rp = ((t * .26) + k * .041 + .5) % 1;
      var ry = rp * h;
      var rg = ctx.createLinearGradient(0, ry - 90, 0, ry + 90);
      rg.addColorStop(0, a(C.out, 0)); rg.addColorStop(.5, a(C.out, .30)); rg.addColorStop(1, a(C.out, 0));
      ctx.fillStyle = rg;
      ctx.fillRect(colX - .5, ry - 90, 1, 180);
    }

    var pool = ctx.createRadialGradient(w * .5, h * .5, 0, w * .5, h * .5, Math.max(w, h) * .62);
    pool.addColorStop(0, a(C.bg, 0)); pool.addColorStop(1, a(C.bg, .55));
    ctx.fillStyle = pool; ctx.fillRect(0, 0, w, h);

    grain(ctx, w, h, t, .04);
  }

  /* ================================================================= the launch film */

  var M = 132;                     // both margins: 132 + 1656 + 132 = 1920
  var CONTENT = W - M * 2;

  /* A cut is an edit, not a dissolve: a warm hairline sweeps down the frame, so the eye reads
     "new shot" rather than "same shot, faded".

     The sweep is timed on the WALL clock, not the story clock. The beats are written on a
     24 second sheet played at twice speed, so a duration written here in story seconds is half as
     long on screen as it says: this used to be .26, which is .13 s of wall time, and a hairline
     crossing the whole frame in an eighth of a second is sampled exactly once by a 24 fps encoder.
     One frame of light is a strobe, not an edit -- a reader saw it as a glitch on the cut -- so the
     sweep now takes SWEEP seconds of wall time, its brightness is an envelope that starts at
     nothing and ends at nothing, and the band is wide enough that no single row is ever lit for
     only one frame. Measured before and after in tools/film_glitch.py; the argument is in
     docs/research/cut-flash.md. */
  /* The cuts are paced to the narration, not to the old silent loop: each beat gets the wall
     time its line needs (4.9 / 6.4 / 7.7 / 6.0 / 7.1 / 7.6 s), which is what a voice-over
     demands and what a silent loop never had to think about. The dispatch below reads this
     array, so moving a cut moves the voice with it -- see tools/make_video.py, which derives
     its cue sheet from this same list. */
  var CUTS = [5.2, 11.6, 19.3, 25.3, 32.4];        // story seconds, where the beats change
  /* How long each beat's own animation was written to last, on the sheet. The windows above are
     now longer than these, so the local clock is stretched to the window: the reveal takes the
     whole beat instead of finishing in the first two seconds and leaving the rest as a still.
     A beat that has finished holds its last composed state -- a closing card that fades to
     nothing three seconds before the end is a film that stopped, not a film that ended. */
  var BEATLEN = [3.7, 3.7, 5.0, 4.8, 4.2, 2.6];
  function beatAt(t) {
    var starts = [0].concat(CUTS), ends = CUTS.concat([FILM]);
    for (var i = 0; i < starts.length; i++) {
      if (t < ends[i] || i === starts.length - 1) {
        var span = ends[i] - starts[i];
        var local = span <= 0 ? 0 : (t - starts[i]) * BEATLEN[i] / span;
        /* the closing card holds at full presence, not at the alpha its own fade-out left it:
           it is the last thing on screen and it has to be readable until the loop restarts */
        var cap = BEATLEN[i] - (i === BEATLEN.length - 1 ? 0.45 : 0.35);
        return { i: i, local: clamp(local, 0, cap) };
      }
    }
    return { i: BEATLEN.length - 1, local: BEATLEN[BEATLEN.length - 1] };
  }
  var SWEEP = .34;                                  // wall seconds for the hairline to cross
  function cutWipe(ctx, t, wall) {
    for (var i = 0; i < CUTS.length; i++) {
      var d = wall - CUTS[i] * FILM / STORY;
      if (d < 0 || d > SWEEP) continue;
      var p = d / SWEEP;
      var y = p * (H + 160) - 80;
      ctx.save();
      ctx.globalAlpha = Math.sin(Math.PI * p);
      /* a hairline, which is what the note above has always said it was: a 2 pixel line with a
         narrow glow. It used to be a 180 pixel band of light, and 180 pixels of light crossing a
         dark frame in an eighth of a second is a flash, not an edit. */
      var g = ctx.createLinearGradient(0, y - 24, 0, y + 24);
      g.addColorStop(0, a(C.warm, 0)); g.addColorStop(.5, a(C.warm, .22)); g.addColorStop(1, a(C.warm, 0));
      ctx.fillStyle = g;
      ctx.fillRect(0, y - 24, W, 48);
      ctx.fillStyle = a(C.warm, .8);
      ctx.fillRect(0, y - 1, W, 2);
      ctx.restore();
    }
  }

  function film(ctx, w, h, t) {
    t = ((t % FILM) + FILM) % FILM;          // wall clock: 0 .. 12
    var wall = t;
    t = t * (STORY / FILM);                  // story clock: 0 .. 24, the sheet untouched
    if (h > w * 1.02) return filmPortrait(ctx, w, h, t, wall);
    var s = w / W;

    /* one camera for the whole film: it never stops creeping in, which is the cheapest
       way to keep every frame -- including the ones that hold -- from being still. */
    var cam = 1 + .035 * (wall / FILM);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.setTransform(s * cam, 0, 0, s * cam, -W * (cam - 1) * s / 2, -H * (cam - 1) * s / 2);

    ground(ctx, W, H, t, 1);

    var b = beatAt(t);
    if (b.i === 0) beatMark(ctx, b.local);
    else if (b.i === 1) beatDescriptor(ctx, b.local);
    else if (b.i === 2) beatMesh(ctx, b.local);
    else if (b.i === 3) beatFront(ctx, b.local);
    else if (b.i === 4) beatNumbers(ctx, b.local);
    else beatCard(ctx, b.local);

    cutWipe(ctx, t, wall);

    /* the slug and the hairline: the only chrome, and it is never a play button. A reader
       can see that this is running, and how far into the loop it is. */
    var chrome = env(t, .25, 1.1, 22.8, 23.85);
    label(ctx, 'TESSERA', M, 84, 14, C.ink, .55 * chrome, 4.4);
    label(ctx, 'LAUNCH FILM', M + 136, 84, 14, C.dim2, .5 * chrome, 4.4);
    var right = 'NO NEW CLAIM';
    ctx.save();
    setFont(ctx, 14, 400, MONO, 4.4);
    var rw = ctx.measureText(right).width;
    ctx.restore();
    label(ctx, right, W - M - rw, 84, 14, C.dim2, .45 * chrome, 4.4);

    var py = H - 42;
    ctx.save();
    ctx.globalAlpha = .13 * chrome; ctx.fillStyle = C.ink;
    ctx.fillRect(M, py, CONTENT, 1);
    ctx.globalAlpha = .9 * chrome; ctx.fillStyle = C.acc;
    ctx.fillRect(M, py - .5, CONTENT * (wall / FILM), 2);
    ctx.restore();

    /* a key light drifting across the frame, and a soft sheen band crossing it: the two
       things that make a held shot read as filmed rather than frozen */
    var lx = W * (.34 + .13 * Math.sin(t * .33)), ly = H * (.34 + .11 * Math.cos(t * .26));
    var key = ctx.createRadialGradient(lx, ly, 0, lx, ly, W * .55);
    key.addColorStop(0, a('#ffd9ac', .05)); key.addColorStop(1, a('#ffd9ac', 0));
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    ctx.fillStyle = key; ctx.fillRect(0, 0, W, H);
    var sp = ((t / 6.5) % 1) * (W + 900) - 450;
    var sheen = ctx.createLinearGradient(sp - 260, 0, sp + 260, H * .35);
    sheen.addColorStop(0, a('#fff0d8', 0)); sheen.addColorStop(.5, a('#fff0d8', .032));
    sheen.addColorStop(1, a('#fff0d8', 0));
    ctx.fillStyle = sheen; ctx.fillRect(0, 0, W, H);
    ctx.restore();

    grain(ctx, W, H, t, .075);
  }

  /* ---- 1. the mark, 0.0 - 3.7 ------------------------------------------------ */
  function beatMark(ctx, t) {
    var out = 1 - win(t, 3.25, 3.7);

    /* the rule opens from the middle, then a length of accent runs along it */
    var rw = easeOutQuint(win(t, .08, 1.05)) * 420;
    rule(ctx, W / 2 - rw, W / 2 + rw, 440, C.ink, .18 * out, 1);
    var sw = easeInOut(win(t, .55, 2.7));
    var sx = mix(W / 2 - 420, W / 2 + 420, sw);
    rule(ctx, sx - 70, sx + 70, 440, C.acc, .8 * out * Math.sin(sw * Math.PI), 1.5);

    settle(ctx, 'TESSERA', W / 2, 596, {
      t: t, at: .3, size: 148, weight: 500, track: 40, stagger: .07, dur: .66,
      rise: 34, align: 'center', color: C.ink, alpha: out
    });

    /* a subline typed on, tracked out, with a caret that stops when the line ends */
    var sub = 'SIGNED HARDWARE · A TYPED DATAPATH';
    var shown = Math.round(win(t, 1.25, 2.55) * sub.length);
    if (shown > 0) {
      ctx.save();
      setFont(ctx, 17, 400, MONO, 6.2);
      var full = ctx.measureText(sub).width;
      var partW = ctx.measureText(sub.slice(0, shown)).width;
      ctx.restore();
      label(ctx, sub.slice(0, shown), W / 2 - full / 2, 680, 17, C.dim, .8 * out, 6.2);
      if (shown < sub.length || Math.floor(t * 2) % 2 === 0) {
        ctx.fillStyle = a(C.acc, .85 * out);
        ctx.fillRect(W / 2 - full / 2 + partW + 3, 662, 9, 19);
      }
    }

    /* a ring opening slowly behind the mark for the whole card */
    var ringP = win(t, .5, 3.6);
    if (ringP > 0 && ringP < 1) {
      ctx.save();
      ctx.globalAlpha = .16 * (1 - ringP) * out;
      ctx.strokeStyle = C.acc; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(W / 2, 560, 220 + ringP * 420, 0, Math.PI * 2); ctx.stroke();
      ctx.restore();
    }

    /* three generation ticks that appear under the mark, then go: the film's title card
       should feel like a plate, not a slide */
    var tickA = env(t, 1.9, 2.3, 3.1, 3.5) * out;
    for (var i = 0; i < 3; i++) {
      var x = W / 2 - 54 + i * 54;
      ctx.fillStyle = a(C.dim2, .8 * tickA);
      ctx.fillRect(x, 760 + Math.sin(t * 1.4 + i) * 3, 30, 1);
    }
  }

  /* ---- 2. the descriptor, 3.7 - 7.4 ------------------------------------------ */
  function beatDescriptor(ctx, t) {
    var out = 1 - win(t, 3.35, 3.7);

    /* a watermark of the array, huge and barely there, drifting behind the type */
    ctx.save();
    ctx.globalAlpha = .55 * out;
    var cs = 104, gap = 18, stp = cs + gap;
    var gx = 1136 + Math.sin(t * .33) * 9, gy = 176 + Math.cos(t * .27) * 7;
    for (var r = 0; r < 6; r++) {
      for (var c = 0; c < 6; c++) {
        var lit = c01(win(t, .1 + (r + c) * .09, .75 + (r + c) * .09));
        ctx.strokeStyle = a(C.ink, .055 + lit * .07);
        ctx.lineWidth = 1;
        ctx.strokeRect(gx + c * stp + .5, gy + r * stp + .5, cs, cs);
        if (lit > .3) {
          ctx.fillStyle = a(C.acc, .05 * lit);
          ctx.fillRect(gx + c * stp, gy + r * stp, cs, cs);
        }
      }
    }
    ctx.restore();

    /* the two sentences, closer to a title sequence than to a slide: big, tight,
       wiped on line by line */
    var L = [
      { s: 'A typed description', at: .06, size: 116, y: 372 },
      { s: 'goes in.', at: .34, size: 116, y: 500 },
      { s: 'Hardware comes out,', at: .95, size: 62, y: 646 },
      { s: 'decided by a bench and', at: 1.16, size: 62, y: 722 },
      { s: 'counted in cells.', at: 1.37, size: 62, y: 798 }
    ];
    for (var i = 0; i < L.length; i++) {
      var p = win(t, L[i].at, L[i].at + .58);
      if (p <= 0) continue;
      (function (line, pp) {
        wiped(ctx, M - 6, line.y - line.size * 1.05, 1240, line.size * 1.35, easeOut(pp), function () {
          text(ctx, line.s, M, line.y + (1 - easeOutQuint(pp)) * 22, {
            size: line.size, weight: 500,
            color: line.size > 80 ? C.ink : C.dim,
            track: -line.size * .024, alpha: out
          });
        });
      })(L[i], p);
    }

    /* the three facts, typed on */
    var fact = 'AN 8 BY 8 MESH · TWO CONV LAYERS · 400 HELD OUT IMAGES';
    var shown = Math.round(win(t, 1.85, 3.0) * fact.length);
    if (shown > 0) {
      rule(ctx, M, M + 84 * easeOut(win(t, 1.6, 2.1)), 900, C.acc, .55 * out, 1);
      label(ctx, fact.slice(0, shown), M, 944, 17, C.dim, .85 * out, 5.2);
      ctx.save();
      setFont(ctx, 17, 400, MONO, 5.2);
      var partW = ctx.measureText(fact.slice(0, shown)).width;
      ctx.restore();
      if (shown < fact.length || Math.floor(t * 2.2) % 2 === 0) {
        ctx.fillStyle = a(C.acc, .85 * out);
        ctx.fillRect(M + partW + 4, 930, 10, 18);
      }
    }

    /* a scan line down the left margin, always moving */
    vrule(ctx, M - 34, 300, 860, C.ink, .07 * out);
    ctx.fillStyle = a(C.acc, .5 * out);
    ctx.fillRect(M - 36, 300 + 560 * (t / 3.7) - 30, 3, 60);
  }

  /* ---- 3. the mesh and 98.75, 7.4 - 12.4 ------------------------------------- */
  function beatMesh(ctx, t) {
    var out = 1 - win(t, 4.62, 5.0);

    var cs = 74, gap = 12, stp = cs + gap;
    var gw = 8 * stp - gap;
    var gx = M, gy = 276;

    /* two crests, half a cycle apart, wrapping where the gaussian has already died: the
       array is never empty in this beat, which is the argument the beat is making */
    var fr = [(( (t - 1.2) / 2.5 + .5) % 1) * 1.3 - .15,
              (( (t - 1.2) / 2.5 ) % 1) * 1.3 - .15];
    var front = Math.max(fr[0], fr[1]);                 // whichever is further along, lit
    var front2 = Math.min(fr[0], fr[1]);

    for (var r = 0; r < 8; r++) {
      for (var c = 0; c < 8; c++) {
        var d = (r + c) / 14;
        var born = c01(win(t, .02 + d * .8, .5 + d * .8));
        if (born <= 0) continue;
        var near = Math.max(Math.exp(-Math.pow((d - fr[0]) / .075, 2)),
                            Math.exp(-Math.pow((d - fr[1]) / .075, 2)));
        var trail = (d < fr[0] ? Math.exp(-(fr[0] - d) / .5) : 0);
        trail = Math.max(trail, d < fr[1] ? Math.exp(-(fr[1] - d) / .5) : 0);
        var lit = clamp(near + trail * .13 + .04, 0, 1);
        var cx = gx + c * stp, cy = gy + r * stp;

        ctx.save();
        ctx.globalAlpha = out * born;
        ctx.fillStyle = a('#0b0705', .6);
        ctx.fillRect(cx, cy, cs, cs);
        if (near > .06) {
          ctx.fillStyle = a(C.acc, .09 * near);
          ctx.fillRect(cx - gap, cy - gap, cs + gap * 2, cs + gap * 2);
        }
        if (lit > .03) ctx.fillStyle = a(C.acc, .05 + lit * .64);
        if (lit > .03) ctx.fillRect(cx, cy, cs, cs);
        ctx.strokeStyle = lit > .04 ? a(C.warm, .16 + lit * .74) : a(C.ink, .13);
        ctx.lineWidth = 1;
        ctx.strokeRect(cx + .5, cy + .5, cs - 1, cs - 1);
        if (lit > .15) {
          ctx.fillStyle = a('#fff4e2', .7 * lit);
          var q = 6 * lit;
          ctx.fillRect(cx + cs / 2 - q / 2, cy + cs / 2 - q / 2, q, q);
        }
        ctx.restore();
      }
    }

    /* the wavefront itself, drawn as a clipped diagonal through the array */
    for (var qi = 0; qi < 2; qi++) {
      var f0 = fr[qi] * 14;
      if (f0 < -.5 || f0 > 14.5) continue;
      var rA = clamp(f0 - 7, 0, 7), cA = f0 - rA;
      var rB = clamp(f0, 0, 7), cB = f0 - rB;
      ctx.save();
      ctx.globalAlpha = out * .8;
      ctx.strokeStyle = a(C.warm, .4);
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(gx + cA * stp + cs / 2, gy + rA * stp + cs / 2);
      ctx.lineTo(gx + cB * stp + cs / 2, gy + rB * stp + cs / 2);
      ctx.stroke();
      ctx.restore();
    }

    label(ctx, 'ONE WAVEFRONT AT A TIME', gx, gy - 42, 15, C.acc, .9 * out * win(t, .3, .8), 4.6);
    label(ctx, '8 × 8 MESH · 64 MULTIPLIERS A TILE · TWO CONV LAYERS', gx, gy + gw + 48, 15, C.dim2,
      .8 * out * win(t, .8, 1.3), 4.4);

    /* the score, counted, on the right */
    var cnt = easeOutQuint(win(t, 1.55, 3.15));
    var xr = 1080;
    rule(ctx, xr, xr + 110 * easeOut(win(t, 1.85, 2.25)), 320, C.acc, .65 * out, 1.5);
    label(ctx, 'ACCURACY, HELD OUT', xr, 372, 15, C.dim2, .85 * out, 4.6);

    if (cnt > .004) {
      ctx.save();
      ctx.globalAlpha = out * win(t, 1.5, 1.75);
      setFont(ctx, 210, 500, SANS, -8);
      var big = (98.75 * cnt).toFixed(2);
      ctx.fillStyle = C.ink;
      ctx.fillText(big, xr, 556);
      var bw = ctx.measureText(big).width;
      setFont(ctx, 84, 400, SANS, 0);
      ctx.fillStyle = a(C.dim, .85);
      ctx.fillText('%', xr + bw + 16, 556);
      ctx.restore();
    }

    var lines = ['ON THE SAME 400 HELD OUT IMAGES,', 'BIT EXACT AGAINST THE REFERENCE'];
    for (var i = 0; i < lines.length; i++) {
      label(ctx, lines[i], xr, 640 + i * 34, 16, C.dim,
        .9 * out * win(t, 2.3 + i * .12, 2.8 + i * .12), 3.8);
    }
    ctx.fillStyle = a(C.ink, .12 * out);
    ctx.fillRect(xr, 730, 660, 2);
    ctx.fillStyle = a(C.ok, .75 * out * win(t, 2.2, 3.2));
    ctx.fillRect(xr, 730, 660 * (98.75 / 100) * cnt, 2);
  }

  /* ---- 4. the front the ten generations measured, 12.4 - 17.2 ----------------- */
  function beatFront(ctx, t) {
    var out = 1 - win(t, 4.5, 4.8);

    var x0 = 400, x1 = 1690, y0 = 336, y1 = 906;
    var cx0 = 40000, cx1 = 82000, cv0 = .35, cv1 = 3.0;
    function px(cells) { return mix(x0, x1, (cells - cx0) / (cx1 - cx0)); }
    function py(cyc) { return mix(y1, y0, (cyc - cv0) / (cv1 - cv0)); }   // fewer cycles, higher

    text(ctx, 'The front, ten generations', M, 208, {
      size: 62, weight: 500, color: C.ink, track: -1.5, alpha: out * win(t, .05, .5)
    });
    text(ctx, 'Each point is a bench run. Cells along the bottom, cycles per tap up the side,',
      M, 262, { size: 32, color: C.dim, alpha: .9 * out * win(t, .25, .8) });
    text(ctx, 'so up and to the right is better.', M, 294,
      { size: 32, color: C.dim, alpha: .9 * out * win(t, .35, .9) });

    var ax = easeOutQuint(win(t, .15, .95));
    rule(ctx, x0, x0 + (x1 - x0) * ax, y1, C.ink, .32 * out);
    vrule(ctx, x0, y1, y1 - (y1 - y0) * ax, C.ink, .32 * out);

    var ticksY = [{ v: 2.75, s: '2.75' }, { v: 2.00, s: '2.00' }, { v: 1.00, s: '1.00' }, { v: 0.50, s: '0.50' }];
    for (var i = 0; i < ticksY.length; i++) {
      var ty = py(ticksY[i].v);
      var al = out * win(t, .5 + i * .07, .9 + i * .07);
      rule(ctx, x0 - 10, x0, ty, C.ink, .22 * al);
      rule(ctx, x0, x1, ty, C.ink, .05 * al);
      text(ctx, ticksY[i].s, x0 - 22, ty + 6, {
        size: 26, font: MONO, color: C.dim2, alpha: .9 * al, align: 'right', track: 1.4
      });
    }
    var ticksX = [{ v: 42192, s: '42,192' }, { v: 60000, s: '60,000' }, { v: 78000, s: '78,000' }];
    for (var j = 0; j < ticksX.length; j++) {
      var tx = px(ticksX[j].v);
      var al2 = out * win(t, .55 + j * .07, .95 + j * .07);
      vrule(ctx, tx, y1, y1 + 10, C.ink, .22 * al2);
      text(ctx, ticksX[j].s, tx, y1 + 40, {
        size: 26, font: MONO, color: C.dim2, alpha: .9 * al2, align: 'center', track: 1.4
      });
    }
    label(ctx, 'CELLS', x1, y1 + 78, 22, C.dim2, .85 * out, 4.6, 'right');
    ctx.save();
    ctx.translate(x0 - 118, (y0 + y1) / 2);
    ctx.rotate(-Math.PI / 2);
    label(ctx, 'CYCLES PER TAP', 0, 0, 22, C.dim2, .85 * out, 4.6);
    ctx.restore();

    /* the frontier: the path the generations actually walked, drawn on */
    var pathP = easeInOut(win(t, 1.15, 3.2));
    if (pathP > 0) {
      ctx.save();
      ctx.globalAlpha = out * .85;
      ctx.strokeStyle = a(C.acc, .6);
      ctx.setLineDash([9, 9]);
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      var pts0 = [[42192, 2.75], [45085, 1.00], [78371, .50]];
      var per = pathP * (pts0.length - 1);
      ctx.moveTo(px(pts0[0][0]), py(pts0[0][1]));
      for (var s2 = 0; s2 < pts0.length - 1; s2++) {
        var q2 = clamp(per - s2, 0, 1);
        if (q2 <= 0) break;
        ctx.lineTo(mix(px(pts0[s2][0]), px(pts0[s2 + 1][0]), q2),
          mix(py(pts0[s2][1]), py(pts0[s2 + 1][1]), q2));
      }
      ctx.stroke();
      ctx.restore();
    }

    /* the points, each with its generation number and the two numbers it stands for.
       08 and 10 sit a hair apart on the 0.50 line, so their blocks are stacked at two
       heights and joined to their dots with leaders rather than set beside them. */
    var pts = [
      { g: '01', cyc: 2.75, cells: 42192, note: 'the baseline', beside: true },
      { g: '06', cyc: 1.00, cells: 45085, note: 'one cycle per tap', beside: true },
      { g: '08', cyc: 0.50, cells: 78371, note: 'two taps a cycle', lift: 96 },
      { g: '10', cyc: 0.50, cells: 78926, note: 'size sweep', lift: 218, hollow: true }
    ];
    for (var k = 0; k < pts.length; k++) {
      var P = pts[k], at = 1.25 + k * .48;
      var pp = easeOutQuint(win(t, at, at + .4));
      if (pp <= 0) continue;
      var X = px(P.cells), Y = py(P.cyc);
      var ring = c01(win(t, at, at + .75));

      ctx.save();
      ctx.globalAlpha = out * pp;
      if (ring < 1) {
        ctx.strokeStyle = a(C.acc, .55 * (1 - ring));
        ctx.lineWidth = 1.4;
        ctx.beginPath(); ctx.arc(X, Y, 10 + ring * 34, 0, Math.PI * 2); ctx.stroke();
      }
      if (P.hollow) {
        ctx.strokeStyle = a(C.warm, .95);
        ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(X, Y, 10.5, 0, Math.PI * 2); ctx.stroke();
      } else {
        ctx.fillStyle = C.acc;
        ctx.beginPath(); ctx.arc(X, Y, 10, 0, Math.PI * 2); ctx.fill();
      }
      ctx.restore();

      /* the block: number, note, cycles, cells. Beside a dot that sits high on the chart,
         above a dot that sits low -- whichever way, the block never covers another one. */
      var beside = !!P.beside;
      var lx = beside ? X + 34 : X - 34;
      var ly = beside ? Y - 12 : Y - P.lift;
      var anchor = beside ? 'left' : 'right';
      var al3 = out * pp;
      ctx.save();
      ctx.globalAlpha = al3 * .45;
      ctx.strokeStyle = C.dim2; ctx.lineWidth = 1;
      ctx.beginPath();
      if (beside) {
        ctx.moveTo(X + 12, Y - 4);
        ctx.lineTo(lx - 6, ly - 10);
      } else {
        ctx.moveTo(X - 12, Y - 10);
        ctx.lineTo(lx + 4, ly + 6);
        ctx.lineTo(lx + 44, ly + 6);
      }
      ctx.stroke();
      ctx.restore();
      text(ctx, P.g, lx, ly, { size: 36, weight: 500, color: P.hollow ? C.warm : C.ink, alpha: al3, align: anchor });
      label(ctx, P.note.toUpperCase(), lx, ly + 34, 22, C.acc, .9 * al3, 3.2, anchor);
      label(ctx, P.cyc.toFixed(2) + ' CYCLES / TAP', lx, ly + 66, 22, C.dim, .95 * al3, 3.0, anchor);
      label(ctx, fmt(P.cells) + ' CELLS', lx, ly + 98, 22, C.dim2, .9 * al3, 3.0, anchor);
    }

    label(ctx, 'MORE CELLS, FEWER CYCLES PER TAP', 1120, 604, 14, C.acc,
      .75 * out * win(t, 2.4, 3.0), 3.8);

    label(ctx, 'THREE OF THE TEN CAME BACK NEGATIVE AND ARE PUBLISHED WITH THEIR NUMBERS',
      M, 972, 14, C.dim2, .85 * out * win(t, 3.3, 3.9), 3.8);
  }

  /* ---- 5. the numbers, 17.2 - 21.4 ------------------------------------------ */
  function beatNumbers(ctx, t) {
    var out = 1 - win(t, 3.95, 4.2);
    var rows = [
      { v: '0.50', unit: 'cycles per tap', what: 'the front, gen 08' },
      { v: '78,371', unit: 'cells', what: 'the whole network, routed' },
      { v: '162.0', unit: 'MHz, estimated', what: 'timing closed by estimate' },
      { v: '43,351', unit: 'cells in the tile', what: 'one tile of the array' }
    ];
    var top = 404, step = 176;

    label(ctx, 'WHAT THE BENCH PRODUCED', M, 244, 15, C.acc, .9 * out * win(t, .1, .5), 4.8);

    for (var i = 0; i < rows.length; i++) {
      var R = rows[i];
      var p = easeOutQuint(win(t, .3 + i * .28, 1.0 + i * .28));
      if (p <= 0) continue;
      var y = top + i * step + (1 - p) * 40;
      var al = out * p;

      rule(ctx, M, M + CONTENT * easeOutQuint(win(t, .25 + i * .28, 1.15 + i * .28)),
        y - 74, C.ink, .16 * al);

      ctx.save();
      ctx.globalAlpha = al;
      setFont(ctx, 126, 500, SANS, -4.2);
      ctx.fillStyle = C.ink;
      ctx.fillText(R.v, M, y);
      var vw = ctx.measureText(R.v).width;
      ctx.restore();

      label(ctx, R.unit, M + vw + 30, y - 26, 20, C.acc, .95 * al, 4.2);
      label(ctx, R.what, M + vw + 30, y + 4, 15, C.dim2, .9 * al, 3.4);
    }

    label(ctx, 'THESE FOUR ARE ON THE SILICON PAGE, EACH WITH ITS TIER',
      M, 1000, 14, C.dim2, .85 * out * win(t, 2.9, 3.4), 3.8);
  }

  /* ---- 6. the card, 21.4 - 24.0 --------------------------------------------- */
  function beatCard(ctx, t) {
    var out = 1 - win(t, 2.12, 2.6);

    rule(ctx, W / 2 - 300, W / 2 + 300, 356, C.ink, .16 * out * win(t, .04, .5));

    settle(ctx, 'measured,', W / 2, 546, {
      t: t, at: .1, size: 128, weight: 500, track: -3.4, stagger: .026, dur: .55,
      rise: 28, align: 'center', color: C.ink, alpha: out
    });
    settle(ctx, 'not claimed', W / 2, 682, {
      t: t, at: .3, size: 128, weight: 500, track: -3.4, stagger: .026, dur: .55,
      rise: 28, align: 'center', color: C.acc, alpha: out
    });

    rule(ctx, W / 2 - 300, W / 2 + 300, 766, C.ink, .16 * out * win(t, .55, 1.05));
    label(ctx, 'EVERY NUMBER HERE IS ON THE SILICON AND GENESIS PAGES, WITH ITS TIER',
      W / 2, 818, 14, C.dim2, .9 * out * win(t, .75, 1.35), 3.6, 'center');
  }


  /* ============================================================ the portrait cut
     Same six beats, same clock, same numbers: re-set for a frame that is taller than it is
     wide. A 1920 by 1080 film shown 390 px across draws its captions at three pixels, so the
     phone gets its own composition rather than a postage stamp of the desktop one. */

  var PW = 1080, PH = 1350, PM = 72;             // portrait frame and margin

  function filmPortrait(ctx, w, h, t, wall) {
    if (wall === undefined) wall = t / (STORY / FILM);
    var s = Math.min(w / PW, h / PH);
    var ox = (w - PW * s) / 2, oy = (h - PH * s) / 2;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = C.bg; ctx.fillRect(0, 0, w, h);
    ctx.setTransform(s, 0, 0, s, ox, oy);

    var cam = 1 + .03 * (wall / FILM);
    ctx.setTransform(s * cam, 0, 0, s * cam,
                     ox - PW * (cam - 1) * s / 2, oy - PH * (cam - 1) * s / 2);
    ground(ctx, PW, PH, t, .8);

    var pb = beatAt(t);
    if (pb.i === 0) pMark(ctx, pb.local);
    else if (pb.i === 1) pWords(ctx, pb.local);
    else if (pb.i === 2) pMesh(ctx, pb.local);
    else if (pb.i === 3) pFront(ctx, pb.local);
    else if (pb.i === 4) pNumbers(ctx, pb.local);
    else pCard(ctx, pb.local);

    for (var i = 0; i < CUTS.length; i++) {
      var d = t - CUTS[i];
      if (d < 0 || d > .26) continue;
      var pr = d / .26, y = easeInOut(pr) * (PH + 160) - 80;
      ctx.save();
      ctx.globalAlpha = .5 * (1 - pr);
      var g = ctx.createLinearGradient(0, y - 70, 0, y + 70);
      g.addColorStop(0, a(C.warm, 0)); g.addColorStop(.5, a(C.warm, .8)); g.addColorStop(1, a(C.warm, 0));
      ctx.fillStyle = g; ctx.fillRect(0, y - 70, PW, 140);
      ctx.restore();
    }

    var lx = PW * (.34 + .13 * Math.sin(t * .33)), ly = PH * (.34 + .11 * Math.cos(t * .26));
    var key = ctx.createRadialGradient(lx, ly, 0, lx, ly, PW * .8);
    key.addColorStop(0, a('#ffd9ac', .05)); key.addColorStop(1, a('#ffd9ac', 0));
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    ctx.fillStyle = key; ctx.fillRect(0, 0, PW, PH);
    var sp = ((t / 6.5) % 1) * (PW + 700) - 350;
    var sheen = ctx.createLinearGradient(sp - 220, 0, sp + 220, PH * .3);
    sheen.addColorStop(0, a('#fff0d8', 0)); sheen.addColorStop(.5, a('#fff0d8', .03));
    sheen.addColorStop(1, a('#fff0d8', 0));
    ctx.fillStyle = sheen; ctx.fillRect(0, 0, PW, PH);
    ctx.restore();

    var chrome = env(t, .25, 1.1, 22.8, 23.85);
    label(ctx, 'TESSERA', PM, 76, 17, C.ink, .5 * chrome, 5);
    label(ctx, 'LAUNCH FILM', PM + 132, 76, 17, C.dim2, .5 * chrome, 5);
    label(ctx, 'NO NEW CLAIM', PW - PM, 76, 17, C.dim2, .45 * chrome, 5, 'right');

    var py = PH - 58;
    ctx.save();
    ctx.globalAlpha = .13 * chrome; ctx.fillStyle = C.ink;
    ctx.fillRect(PM, py, PW - PM * 2, 1.5);
    ctx.globalAlpha = .9 * chrome; ctx.fillStyle = C.acc;
    ctx.fillRect(PM, py - .75, (PW - PM * 2) * (wall / FILM), 3);
    ctx.restore();

    grain(ctx, PW, PH, t, .07);
  }

  function pMark(ctx, t) {
    var out = 1 - win(t, 3.25, 3.7);
    var rw = easeOutQuint(win(t, .08, 1.05)) * 250;
    rule(ctx, PW / 2 - rw, PW / 2 + rw, 596, C.ink, .18 * out, 1.5);
    var sw = easeInOut(win(t, .55, 2.7)), sx = mix(PW / 2 - 250, PW / 2 + 250, sw);
    rule(ctx, sx - 44, sx + 44, 596, C.acc, .8 * out * Math.sin(sw * Math.PI), 2);

    settle(ctx, 'TESSERA', PW / 2, 730, {
      t: t, at: .3, size: 96, weight: 500, track: 26, stagger: .07, dur: .66,
      rise: 26, align: 'center', color: C.ink, alpha: out
    });

    var sub = ['SIGNED HARDWARE ·', 'A TYPED DATAPATH'];
    var shown = Math.round(win(t, 1.25, 2.5) * 34);
    if (shown > 0) {
      var whole = sub.join(' ');
      var cut = whole.slice(0, shown);
      var lines = cut.length <= 17 ? [cut] : [sub[0], cut.slice(18)];
      for (var i = 0; i < lines.length; i++) {
        if (lines[i]) label(ctx, lines[i], PW / 2, 806 + i * 34, 21, C.dim, .8 * out, 6, 'center');
      }
      if (shown < whole.length || Math.floor(t * 2) % 2 === 0) {
        ctx.fillStyle = a(C.acc, .85 * out);
        ctx.fillRect(PW / 2 - 6, 812 + (lines.length - 1) * 34, 12, 22);
      }
    }
  }

  function pWords(ctx, t) {
    var out = 1 - win(t, 3.35, 3.7);
    var L = [
      { s: 'A typed', at: .06, size: 92, y: 470 },
      { s: 'description', at: .22, size: 92, y: 566 },
      { s: 'goes in.', at: .38, size: 92, y: 662 },
      { s: 'Hardware comes out,', at: 1.0, size: 46, y: 820 },
      { s: 'decided by a bench', at: 1.18, size: 46, y: 884 },
      { s: 'and counted in cells.', at: 1.36, size: 46, y: 948 }
    ];
    for (var i = 0; i < L.length; i++) {
      var p = win(t, L[i].at, L[i].at + .58);
      if (p <= 0) continue;
      (function (line, pp) {
        wiped(ctx, PM - 4, line.y - line.size * 1.05, PW - PM * 2 + 8, line.size * 1.35,
          easeOut(pp), function () {
            text(ctx, line.s, PM, line.y + (1 - easeOutQuint(pp)) * 18, {
              size: line.size, weight: 500, color: line.size > 70 ? C.ink : C.dim,
              track: -line.size * .024, alpha: out
            });
          });
      })(L[i], p);
    }
    var fact = ['AN 8 BY 8 MESH ·', 'TWO CONV LAYERS ·', '400 HELD OUT IMAGES'];
    var shown = Math.round(win(t, 1.9, 3.0) * 58);
    var whole = fact.join(' ');
    if (shown > 0) {
      rule(ctx, PM, PM + 70 * easeOut(win(t, 1.7, 2.2)), 1090, C.acc, .55 * out, 1.5);
      var cut = whole.slice(0, shown);
      for (var j = 0; j < fact.length; j++) {
        var line = cut.slice(j * 20, (j + 1) * 20);
        if (line) label(ctx, line.trim(), PM, 1136 + j * 40, 21, C.dim, .85 * out, 4.4);
      }
    }
  }

  function pMesh(ctx, t) {
    var out = 1 - win(t, 4.62, 5.0);
    var cs = 84, gap = 12, stp = cs + gap;
    var gw = 8 * stp - gap;                       // 8 * 96 - 12 = 756
    var gx = (PW - gw) / 2, gy = 216;

    var fr = [(( (t - 1.2) / 2.5 + .5) % 1) * 1.3 - .15,
              (( (t - 1.2) / 2.5 ) % 1) * 1.3 - .15];

    for (var r = 0; r < 8; r++) {
      for (var c = 0; c < 8; c++) {
        var d = (r + c) / 14;
        var born = c01(win(t, .02 + d * .8, .5 + d * .8));
        if (born <= 0) continue;
        var near = Math.max(Math.exp(-Math.pow((d - fr[0]) / .075, 2)),
                            Math.exp(-Math.pow((d - fr[1]) / .075, 2)));
        var trail = Math.max(d < fr[0] ? Math.exp(-(fr[0] - d) / .5) : 0,
                             d < fr[1] ? Math.exp(-(fr[1] - d) / .5) : 0);
        var lit = clamp(near + trail * .13 + .04, 0, 1);
        var cx = gx + c * stp, cy = gy + r * stp;
        ctx.save();
        ctx.globalAlpha = out * born;
        ctx.fillStyle = a('#0b0705', .6);
        ctx.fillRect(cx, cy, cs, cs);
        if (near > .06) {
          ctx.fillStyle = a(C.acc, .09 * near);
          ctx.fillRect(cx - gap, cy - gap, cs + gap * 2, cs + gap * 2);
        }
        if (lit > .03) {
          ctx.fillStyle = a(C.acc, .05 + lit * .64);
          ctx.fillRect(cx, cy, cs, cs);
        }
        ctx.strokeStyle = lit > .04 ? a(C.warm, .16 + lit * .74) : a(C.ink, .13);
        ctx.lineWidth = 1.5;
        ctx.strokeRect(cx + .5, cy + .5, cs - 1, cs - 1);
        if (lit > .15) {
          ctx.fillStyle = a('#fff4e2', .7 * lit);
          var q = 7 * lit;
          ctx.fillRect(cx + cs / 2 - q / 2, cy + cs / 2 - q / 2, q, q);
        }
        ctx.restore();
      }
    }
    label(ctx, 'ONE WAVEFRONT AT A TIME', PM, 166, 19, C.acc, .9 * out * win(t, .3, .8), 4.6);
    label(ctx, '8 × 8 MESH · 64 MULTIPLIERS A TILE', PM, gy + gw + 46, 19, C.dim2,
      .8 * out * win(t, .8, 1.3), 4.0);

    var cnt = easeOutQuint(win(t, 1.55, 3.15));
    label(ctx, 'ACCURACY, HELD OUT', PM, 1072, 19, C.dim2, .85 * out, 4.4);
    if (cnt > .004) {
      ctx.save();
      ctx.globalAlpha = out * win(t, 1.5, 1.75);
      setFont(ctx, 118, 500, SANS, -4);
      var big = (98.75 * cnt).toFixed(2);
      ctx.fillStyle = C.ink;
      ctx.fillText(big, PM, 1188);
      var bw = ctx.measureText(big).width;
      setFont(ctx, 54, 400, SANS, 0);
      ctx.fillStyle = a(C.dim, .9);
      ctx.fillText('%', PM + bw + 12, 1188);
      ctx.restore();
    }
    var lines = ['ON THE SAME 400 HELD OUT IMAGES,', 'BIT EXACT AGAINST THE REFERENCE'];
    for (var i = 0; i < lines.length; i++) {
      label(ctx, lines[i], PM, 1238 + i * 32, 19, C.dim,
        .9 * out * win(t, 2.3 + i * .1, 2.8 + i * .1), 3.2);
    }
  }

  function pFront(ctx, t) {
    var out = 1 - win(t, 4.5, 4.8);
    var x0 = 190, x1 = PW - PM, y0 = 520, y1 = 1120;
    var cx0 = 40000, cx1 = 82000, cv0 = .35, cv1 = 3.0;
    function px(cells) { return mix(x0, x1, (cells - cx0) / (cx1 - cx0)); }
    function py(cyc) { return mix(y1, y0, (cyc - cv0) / (cv1 - cv0)); }

    text(ctx, 'The front,', PM, 250, {
      size: 66, weight: 500, color: C.ink, track: -1.6, alpha: out * win(t, .05, .5)
    });
    text(ctx, 'ten generations', PM, 330, {
      size: 66, weight: 500, color: C.ink, track: -1.6, alpha: out * win(t, .15, .6)
    });
    text(ctx, 'Cells along the bottom,', PM, 400, {
      size: 32, color: C.dim, alpha: .9 * out * win(t, .3, .85)
    });
    text(ctx, 'cycles per tap up the side.', PM, 436, {
      size: 32, color: C.dim, alpha: .9 * out * win(t, .38, .95)
    });

    var ax = easeOutQuint(win(t, .15, .95));
    rule(ctx, x0, x0 + (x1 - x0) * ax, y1, C.ink, .32 * out, 1.5);
    vrule(ctx, x0, y1, y1 - (y1 - y0) * ax, C.ink, .32 * out);

    var ticksY = [{ v: 2.75, s: '2.75' }, { v: 1.00, s: '1.00' }, { v: 0.50, s: '0.50' }];
    for (var i = 0; i < ticksY.length; i++) {
      var ty = py(ticksY[i].v), al = out * win(t, .5 + i * .07, .9 + i * .07);
      rule(ctx, x0 - 12, x0, ty, C.ink, .22 * al, 1.5);
      rule(ctx, x0, x1, ty, C.ink, .05 * al, 1);
      text(ctx, ticksY[i].s, x0 - 26, ty + 8, {
        size: 36, font: MONO, color: C.dim2, alpha: .9 * al, align: 'right', track: 1.6
      });
    }
    var ticksX = [{ v: 42192, s: '42,192' }, { v: 78000, s: '78,000' }];
    for (var j = 0; j < ticksX.length; j++) {
      var tx = px(ticksX[j].v), al2 = out * win(t, .55 + j * .07, .95 + j * .07);
      vrule(ctx, tx, y1, y1 + 12, C.ink, .22 * al2);
      text(ctx, ticksX[j].s, tx, y1 + 44, {
        size: 36, font: MONO, color: C.dim2, alpha: .9 * al2, align: 'center', track: 1.6
      });
    }

    var pathP = easeInOut(win(t, 1.15, 3.2));
    if (pathP > 0) {
      ctx.save();
      ctx.globalAlpha = out * .85;
      ctx.strokeStyle = a(C.acc, .6);
      ctx.setLineDash([10, 10]); ctx.lineWidth = 2;
      ctx.beginPath();
      var pts0 = [[42192, 2.75], [45085, 1.00], [78371, .50]];
      var per = pathP * (pts0.length - 1);
      ctx.moveTo(px(pts0[0][0]), py(pts0[0][1]));
      for (var s2 = 0; s2 < pts0.length - 1; s2++) {
        var q2 = clamp(per - s2, 0, 1);
        if (q2 <= 0) break;
        ctx.lineTo(mix(px(pts0[s2][0]), px(pts0[s2 + 1][0]), q2),
          mix(py(pts0[s2][1]), py(pts0[s2 + 1][1]), q2));
      }
      ctx.stroke();
      ctx.restore();
    }

    var pts = [
      { g: '01', cyc: 2.75, cells: 42192, beside: 1 },
      { g: '06', cyc: 1.00, cells: 45085, beside: 1 },
      { g: '08', cyc: 0.50, cells: 78371, beside: -1, lift: 84 },
      { g: '10', cyc: 0.50, cells: 78926, beside: -1, hollow: true, lift: 178 }
    ];
    for (var k = 0; k < pts.length; k++) {
      var P = pts[k], at = 1.25 + k * .48;
      var pp = easeOutQuint(win(t, at, at + .4));
      if (pp <= 0) continue;
      var X = px(P.cells), Y = py(P.cyc), ring = c01(win(t, at, at + .75));
      ctx.save();
      ctx.globalAlpha = out * pp;
      if (ring < 1) {
        ctx.strokeStyle = a(C.acc, .55 * (1 - ring)); ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(X, Y, 12 + ring * 30, 0, Math.PI * 2); ctx.stroke();
      }
      if (P.hollow) {
        ctx.strokeStyle = a(C.warm, .95); ctx.lineWidth = 2.5;
        ctx.beginPath(); ctx.arc(X, Y, 12, 0, Math.PI * 2); ctx.stroke();
      } else {
        ctx.fillStyle = C.acc;
        ctx.beginPath(); ctx.arc(X, Y, 11, 0, Math.PI * 2); ctx.fill();
      }
      ctx.restore();

      var al3 = out * pp;
      if (P.beside > 0) {
        text(ctx, P.g, X + 26, Y + 4, { size: 36, weight: 500, color: C.ink, alpha: al3 });
        label(ctx, P.cyc.toFixed(2) + ' CYCLES/TAP', X + 26, Y + 34, 16, C.dim, .95 * al3, 2.6);
        label(ctx, fmt(P.cells) + ' CELLS', X + 26, Y + 60, 16, C.dim2, .9 * al3, 2.6);
      } else {
        var ly = Y - (P.lift || 74);
        var lx = X - 40;
        ctx.save();
        ctx.globalAlpha = al3 * .45;
        ctx.strokeStyle = C.dim2; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(X - 14, Y - 12); ctx.lineTo(lx + 8, ly + 8);
        ctx.lineTo(lx + 70, ly + 8); ctx.stroke();
        ctx.restore();
        text(ctx, P.g, lx, ly, { size: 36, weight: 500, color: P.hollow ? C.warm : C.ink,
          alpha: al3, align: 'right' });
        label(ctx, P.cyc.toFixed(2) + ' CYCLES/TAP', lx, ly + 28, 16, C.dim, .95 * al3, 2.6, 'right');
        label(ctx, fmt(P.cells) + ' CELLS', lx, ly + 54, 16, C.dim2, .9 * al3, 2.6, 'right');
      }
    }

    label(ctx, 'THREE OF THE TEN CAME BACK NEGATIVE', PM, 1244, 18, C.dim2,
      .85 * out * win(t, 3.3, 3.9), 3.4);
    label(ctx, 'AND ARE PUBLISHED WITH THEIR NUMBERS', PM, 1278, 18, C.dim2,
      .85 * out * win(t, 3.4, 4.0), 3.4);
  }

  function pNumbers(ctx, t) {
    var out = 1 - win(t, 3.95, 4.2);
    var rows = [
      { v: '0.50', unit: 'cycles per tap', what: 'the front, gen 08' },
      { v: '78,371', unit: 'cells', what: 'the whole network, routed' },
      { v: '162.0', unit: 'MHz, estimated', what: 'timing closed by estimate' },
      { v: '43,351', unit: 'cells in the tile', what: 'one tile of the array' }
    ];
    label(ctx, 'WHAT THE BENCH PRODUCED', PM, 300, 19, C.acc, .9 * out * win(t, .1, .5), 4.6);
    for (var i = 0; i < rows.length; i++) {
      var R = rows[i];
      var p = easeOutQuint(win(t, .3 + i * .28, 1.0 + i * .28));
      if (p <= 0) continue;
      var y = 430 + i * 232 + (1 - p) * 34, al = out * p;
      rule(ctx, PM, PM + (PW - PM * 2) * easeOutQuint(win(t, .25 + i * .28, 1.15 + i * .28)),
        y - 104, C.ink, .16 * al, 1.5);
      text(ctx, R.v, PM, y, { size: 92, weight: 500, color: C.ink, track: -3, alpha: al });
      label(ctx, R.unit, PM, y + 40, 22, C.acc, .95 * al, 3.6);
      label(ctx, R.what, PM, y + 76, 19, C.dim2, .9 * al, 3.0);
    }
    label(ctx, 'THESE FOUR ARE ON THE SILICON PAGE, WITH THEIR TIERS', PM, 1270, 18, C.dim2,
      .85 * out * win(t, 2.9, 3.4), 3.2);
  }

  function pCard(ctx, t) {
    var out = 1 - win(t, 2.12, 2.6);
    rule(ctx, PM, PW - PM, 520, C.ink, .16 * out * win(t, .04, .5), 1.5);
    settle(ctx, 'measured,', PW / 2, 700, {
      t: t, at: .1, size: 88, weight: 500, track: -2.4, stagger: .026, dur: .55,
      rise: 22, align: 'center', color: C.ink, alpha: out
    });
    settle(ctx, 'not claimed', PW / 2, 800, {
      t: t, at: .3, size: 88, weight: 500, track: -2.4, stagger: .026, dur: .55,
      rise: 22, align: 'center', color: C.acc, alpha: out
    });
    rule(ctx, PM, PW - PM, 872, C.ink, .16 * out * win(t, .55, 1.05), 1.5);
    var lines = ['EVERY NUMBER HERE IS ON THE', 'SILICON AND GENESIS PAGES,', 'WITH ITS TIER'];
    for (var i = 0; i < lines.length; i++) {
      label(ctx, lines[i], PW / 2, 924 + i * 38, 18, C.dim2,
        .9 * out * win(t, .75 + i * .08, 1.35 + i * .08), 3.4, 'center');
    }
  }

  /* ====================================================================== mounting */

  var REDUCED = false;
  try { REDUCED = !!(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches); }
  catch (e) { REDUCED = false; }

  /* one rAF for the whole page, and nothing runs off screen */
  var live = [];
  var running = false;
  function tick(now) {
    var any = false;
    for (var i = 0; i < live.length; i++) {
      var m = live[i];
      if (!m.visible) continue;
      any = true;
      if (m.t0 === null) m.t0 = now;
      m.draw(m.offset + (now - m.t0) / 1000);
    }
    running = any;
    if (any) root.requestAnimationFrame(tick);
  }
  function kick() { if (!running) { running = true; root.requestAnimationFrame(tick); } }

  function mount(canvas, kind, opts) {
    opts = opts || {};
    var m = {
      kind: kind, canvas: canvas, ctx: canvas.getContext('2d'), visible: false,
      t0: null, offset: opts.offset || 0, draw: null
    };
    var maxW = kind === 'film' ? 1680 : 1600;

    function size() {
      var dpr = root.devicePixelRatio || 1;
      var r = canvas.getBoundingClientRect();
      var cssW = Math.max(1, r.width);
      var scale = Math.min(dpr, maxW / cssW);
      var w = Math.round(cssW * scale), h = Math.round(Math.max(1, r.height) * scale);
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w; canvas.height = h;
        return true;
      }
      return false;
    }
    var pctEl = kind === 'film' ? document.getElementById('filmPct') : null;
    var lastSec = -1;
    m.draw = function (t) {
      if (kind === 'film') {
        film(m.ctx, canvas.width, canvas.height, t);
        if (pctEl) {
          var sec = Math.floor(((t % FILM) + FILM) % FILM);
          if (sec !== lastSec) { pctEl.textContent = sec; lastSec = sec; }
        }
      } else machine(m.ctx, canvas.width, canvas.height, t);
    };
    m.render = function (t) { m.draw(t); };

    var ro = root.ResizeObserver ? new root.ResizeObserver(function () { size(); m.draw(m.offset); }) : null;
    if (ro) ro.observe(canvas);

    if (REDUCED) {
      size();
      m.draw(opts.still === undefined ? (kind === 'film' ? 4.6 : 2.1) : opts.still);
      canvas.setAttribute('data-still', '1');
      return m;
    }

    var io = root.IntersectionObserver ? new root.IntersectionObserver(function (es) {
      for (var i = 0; i < es.length; i++) {
        m.visible = es[i].isIntersecting;
        if (m.visible) { if (m.t0 === null) m.t0 = performance.now(); kick(); }
      }
    }, { rootMargin: '120px' }) : null;
    if (io) io.observe(canvas); else { m.visible = true; kick(); }

    /* pause when the tab is hidden: a background tab should not burn a core */
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) { running = false; }
      else if (m.visible) { m.t0 = performance.now(); m.offset = 0; kick(); }
    });

    size();
    m.draw(m.offset);
    live.push(m);
    return m;
  }

  function boot() {
    var els = document.querySelectorAll('canvas[data-motion]');
    for (var i = 0; i < els.length; i++) {
      var el = els[i], kind = el.getAttribute('data-motion');
      if (kind === 'still') continue;                       // already drawn, leave it alone
      mount(el, kind === 'film' ? 'film' : 'machine', {});
    }
  }

  root.TesseraMotion = {
    FILM: FILM, HERO: HERO, W: W, H: H,
    render: function (kind, ctx, w, h, t) {
      if (kind === 'film') film(ctx, w, h, t);
      else machine(ctx, w, h, t);
    },
    mount: mount,
    reduced: function () { return REDUCED; }
  };

  /* the faces have to be in before the first frame, or the mark is set in Arial for a
     moment. Wait for them, then draw; the canvas is blank for that one round trip at
     most, and it is the same wait the text on the page has. */
  function start() {
    if (document.fonts && document.fonts.load) {
      Promise.all([
        document.fonts.load('500 96px Inter'),
        document.fonts.load('400 14px Inter')
      ]).then(boot, boot);
    } else boot();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})(window);
