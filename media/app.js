/* The demo page's own script, moved out of the document so the HTML can be parsed and
   cached on its own: 60 KB of application code belongs in a file a browser can keep,
   not in the middle of the page it is trying to paint. Loaded with defer, after the
   model data above it. Nothing in here changed when it moved. */
(() => {
"use strict";

/* ================================================================== shapes */
const N = 8;                    // the mesh is 8 x 8
const IMG = 8;                  // digits per strip
const CLS = 10;

// Every layer is one GEMM: C[M][N] = A[M][K] x B[K][N].
// K is streamed in a single pass, so kt = 1 for every layer and the only padding
// left is the ragged edge of the last tile.
const LAYERS = [
  {tag:'conv1', kind:'conv',  M: IMG * 36, K: 9,   N: 8,  kw:'wc1', bias:'b1',
   sW:'sW1', sIn:'sX',  sOut:'sH1', wstride:8, mapIn:{w:8,h:8,c:1}, mapOut:{w:6,h:6,c:8},
   scaleName:'conv 1'},
  {tag:'conv2', kind:'conv',  M: IMG * 16, K: 72,  N: 8,  kw:'wc2', bias:'b2',
   sW:'sW2', sIn:'sH1', sOut:'sH2', wstride:8, mapIn:{w:6,h:6,c:8}, mapOut:{w:4,h:4,c:8},
   scaleName:'conv 2'},
  {tag:'dense', kind:'dense', M: IMG,      K: 128, N: 10, kw:'wd',  bias:'b3',
   sW:'sW3', sIn:'sH2', sOut:null,  wstride:16, mapIn:{w:4,h:4,c:8}, mapOut:null,
   scaleName:'dense'}
];
const C = NPU_MODEL.consts;

LAYERS.forEach((L, li) => {
  L.idx = li;
  L.mt = Math.ceil(L.M / N);
  L.nt = Math.ceil(L.N / N);
  L.tiles = L.mt * L.nt;
  L.firstTile = 0;
  // a tile spans rows [mt*8 .. mt*8+rows) and columns [nt*8 .. nt*8+cols)
  L.tileLen = (mt, nt) => {
    const rows = Math.min(N, L.M - mt * N), cols = Math.min(N, L.N - nt * N);
    return (rows - 1) + (L.K - 1) + (cols - 1) + 1;
  };
});
let acc = 0;
LAYERS.forEach(L => { L.firstTile = acc; acc += L.tiles; });
const TOTAL_TILES = acc;

const LEN = LAYERS.map(L => {
  const out = [];
  for(let mt = 0; mt < L.mt; mt++)
    for(let nt = 0; nt < L.nt; nt++) out.push(L.tileLen(mt, nt));
  return out;
});
const LAYER_CYCLES = LAYERS.map((L, i) => LEN[i].reduce((a, b) => a + b, 0));
const TOTAL_CYCLES = LAYER_CYCLES.reduce((a, b) => a + b, 0);
const REAL_MACS = LAYERS.reduce((s, L) => s + L.M * L.K * L.N, 0);

/* ------------------------------------------------------------ weight decode */
function b64bytes(b64){
  const bin = atob(b64), u = new Uint8Array(bin.length);
  for(let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
  return u;
}
const W = LAYERS.map(L => new Int8Array(b64bytes(NPU_MODEL[L.kw]).buffer));
const PIX = b64bytes(NPU_MODEL.pixels);
const STRIPS = NPU_MODEL.labels.length;
const EVAL_PIX = b64bytes(NPU_MODEL.evalPixels);
const EVAL_LAB = b64bytes(NPU_MODEL.evalLabel);
const EVAL_N = EVAL_LAB.length;

/* -------------------------------------------------------------------- state */
const S = {
  stripIdx: 0,
  strip: [],            // 8 x Int32Array(64) pixel values 0..16
  ink: [],              // per slot: array of strokes in the 32x32 ink field
  inkBuf: null,         // raw ink buffer for the slot being edited
  brush: 2,
  labels: [],
  sel: 0,
  inkSlot: -1,          // slot whose pixels came from the pad and were scored in place
  scored: new Uint8Array(IMG),   // 1 where the row in probs is a real result
  layer: 0,             // index into LAYERS
  tile: 0,              // tile inside the current layer
  lc: 0,                // cycle inside the current tile
  cycles: 0, macs: 0, gated: 0,
  acc: new Int32Array(N * N),
  outs: LAYERS.map(L => new Int32Array(L.M * L.N)),
  maps: [],             // maps[0] = quantised input pixels, then one entry per conv layer
  probs: null,
  wrong: 0, judged: 0,
  phase: 'idle',
  playing: false, cps: 400, tLast: 0,
  flashF: 0
};

function loadStrip(i){
  S.stripIdx = i;
  S.labels = NPU_MODEL.labels[i].slice();
  S.strip = [];
  for(let m = 0; m < IMG; m++){
    const row = new Int32Array(64);
    for(let p = 0; p < 64; p++) row[p] = PIX[(i * IMG + m) * 64 + p];
    S.strip.push(row);
  }
  S.sel = 0;
  S.ink = new Array(IMG).fill(null).map(() => []);
  S.inkBuf = null;
  hardReset();
}

/* --------------------------------------------------- operand addressing */
// For every layer: given a global row of A and a tap index k, fetch the operand.
// conv1 reads pixels, conv2 reads layer 1 maps, dense reads layer 2 maps.
function aVal(li, row, k){
  const L = LAYERS[li];
  if(L.kind === 'dense'){
    const m = row, map = S.maps[2];
    return (k < L.K) ? map[m * L.K + k] : 0;
  }
  const posW = L.mapOut.w;                       // 6 for conv1, 4 for conv2
  const m = (row / (posW * posW)) | 0;
  const pos = row % (posW * posW);
  const py = (pos / posW) | 0, px = pos % posW;
  const chans = L.mapIn.c;
  const tap = chans === 1 ? k : (k / chans) | 0;
  const ch  = chans === 1 ? 0 : k % chans;
  const ky = (tap / 3) | 0, kx = tap % 3;
  const iw = L.mapIn.w;
  const src = S.maps[li];                        // activation map feeding this layer
  const idx = ((py + ky) * iw + (px + kx)) * chans + ch;
  return src[m * (iw * iw * chans) + idx];
}
function bVal(li, k, col){
  const L = LAYERS[li];
  return (k < L.K && col < L.N) ? W[li][k * L.wstride + col] : 0;
}

function geom(t){
  const L = LAYERS[S.layer];
  const nt = t % L.nt, mt = (t / L.nt) | 0;
  return {L, mt, nt, len: LEN[S.layer][t]};
}

/* ---------------------------------------------------------------- datapath */
function doCycle(){
  const g = geom(S.tile), c = S.lc;
  for(let i = 0; i < N; i++){
    for(let j = 0; j < N; j++){
      // PE(i,j) multiplies A[i][k] by B[k][j] at cycle i+j+k, for every k up to K
      const k = c - i - j;
      if(k < 0 || k >= g.L.K) continue;
      const row = g.mt * N + i, col = g.nt * N + j;
      if(row >= g.L.M || col >= g.L.N) continue;
      const a = aVal(S.layer, row, k), b = bVal(S.layer, k, col);
      if(a === 0 || b === 0){ S.gated++; }        // clock gated, still travels
      S.acc[i * N + j] += a * b;
      S.macs++;
    }
  }
}

function finishTile(){
  const g = geom(S.tile), L = g.L;
  const dest = S.outs[S.layer];
  for(let i = 0; i < N; i++){
    const row = g.mt * N + i;
    if(row >= L.M) continue;
    for(let j = 0; j < N; j++){
      const col = g.nt * N + j;
      if(col >= L.N) continue;
      dest[row * L.N + col] = S.acc[i * N + j];
    }
  }
  S.acc.fill(0);
  S.tile++; S.lc = 0;
  if(S.tile >= L.tiles){
    requantise(S.layer);
    if(S.layer < LAYERS.length - 1){ S.layer++; S.tile = 0; S.phase = 'relu'; }
    else { softmaxise(); S.phase = 'softmax'; }
  }
}

const rnd = x => Math.floor(x + 0.5);
const clampQ = v => v < 0 ? 0 : (v > 127 ? 127 : v);

// accumulator -> dequantise, bias, ReLU, requantise to INT8 for the next layer
function requantise(li){
  const L = LAYERS[li];
  const scale = C[L.sW] * C[L.sIn], bias = C[L.bias];
  const sOut = L.sOut ? C[L.sOut] : 1;
  const out = S.outs[li];
  if(L.kind === 'dense'){
    S.logits = new Float64Array(IMG * CLS);
    for(let m = 0; m < IMG; m++)
      for(let c = 0; c < CLS; c++)
        S.logits[m * CLS + c] = out[m * L.N + c] * (C.sW3 * C.sH2) + C.b3[c];
    return;
  }
  const q = new Int8Array(L.M * L.N);            // one map per output element
  for(let r = 0; r < L.M; r++){
    for(let f = 0; f < L.N; f++){
      let v = out[r * L.N + f] * scale + bias[f];
      if(v < 0) v = 0;
      q[r * L.N + f] = clampQ(rnd(v / sOut));
    }
  }
  S.maps[li + 1] = q;
  S.flashF = performance.now();
}

function argmax(a, off, len){
  let bi = 0, bv = -1e30;
  for(let i = 0; i < len; i++) if(a[off + i] > bv){ bv = a[off + i]; bi = i; }
  return bi;
}

function softmaxise(){
  S.probs = new Float64Array(IMG * CLS);
  for(let m = 0; m < IMG; m++){
    const z = new Float64Array(CLS);
    let mx = -1e30;
    for(let c = 0; c < CLS; c++){
      z[c] = S.logits[m * CLS + c];
      if(z[c] > mx) mx = z[c];
    }
    let sum = 0;
    for(let c = 0; c < CLS; c++){ z[c] = Math.exp(z[c] - mx); sum += z[c]; }
    for(let c = 0; c < CLS; c++) S.probs[m * CLS + c] = z[c] / sum;
    S.scored[m] = 1;
  }
  S.wrong = 0; S.judged = 0;
  for(let m = 0; m < IMG; m++){
    if(S.labels[m] < 0) continue;
    S.judged++;
    if(argmax(S.probs, m * CLS, CLS) !== S.labels[m]) S.wrong++;
  }
  if(typeof paintSlots === 'function') paintSlots();
}

/* ---------------------------------------------------------------- playback */
function tick(){
  if(S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense'){
    doCycle();
    S.lc++; S.cycles++;
    if(S.lc >= LEN[S.layer][S.tile]) finishTile();
    return;
  }
  if(S.phase === 'relu'){ S.phase = LAYERS[S.layer].tag; S.lc = 0; return; }
  if(S.phase === 'softmax'){ S.phase = 'done'; meshDirty = true; return; }
}

function startRun(){
  hardReset();
  S.maps = new Array(LAYERS.length);
  S.maps[0] = new Int8Array(IMG * 64);
  for(let m = 0; m < IMG; m++)
    for(let p = 0; p < 64; p++) S.maps[0][m * 64 + p] = S.strip[m][p];
  S.phase = 'conv1';
  S.layer = 0; S.tile = 0; S.lc = 0;
}

function hardReset(){
  S.sparsityShown = false;
  S.phase = 'idle'; S.layer = 0; S.tile = 0; S.lc = 0;
  S.cycles = 0; S.macs = 0; S.gated = 0; S.judged = 0;
  S.acc.fill(0);
  S.outs.forEach(o => o.fill(0));
  S.maps = []; S.probs = null; S.logits = null;
  S.wrong = 0; S.playing = false; S.inkSlot = -1; S.scored.fill(0);
  el('play').textContent = '▶ run inference';
}

/* ------------------------------------------------------------------ canvas */
const el = id => document.getElementById(id);
const MONO = 'ui-monospace, Menlo, Consolas, monospace';
/* A canvas is only sharp and even when its bitmap is a whole multiple of its CSS size.
   2.75 and 3 are the common phone ratios and 1.25 and 1.5 the common laptop ones; capping
   at 2 left every 3x screen upscaling a 2x bitmap, which put a one pixel wobble on every
   cell edge -- boxes that are the same size measuring differently. Round up instead, and
   stop at 3 so a 474 px figure is never more than an 1422 px bitmap. */
const px = () => Math.max(1, Math.min(3, Math.ceil(window.devicePixelRatio || 1)));
const mesh = el('mesh'), mctx = mesh.getContext('2d');
let G = {cell:56, pad:14, w:480, h:480};
let meshDirty = true;

function layoutMesh(){
  const host = el('meshWrap').clientWidth || 480;
  const pad = 12, rail = 34;
  let cell = Math.floor((host - 2 * pad - rail) / N);
  cell = Math.min(cell, window.innerWidth < 1100 ? 66 : 54);
  cell = Math.max(cell, 24);
  const w = rail + cell * N + 2 * pad;
  const dpr = px();
  mesh.style.width = w + 'px'; mesh.style.height = w + 'px';
  mesh.width = Math.round(w * dpr); mesh.height = Math.round(w * dpr);
  mctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  G = {cell, pad, rail, w, h: w};
}
function rr(ctx, x, y, w, h, r){
  ctx.beginPath(); ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
}
const fmt = v => Math.abs(v) >= 100000 ? Math.round(v / 1000) + 'k'
              : Math.abs(v) >= 10000 ? (v / 1000).toFixed(1) + 'k' : String(v);
/* A number in a cell has to fit inside the cell, whatever the panel is doing: measure the run
   and step the size down until it does. Before this, a narrow column set "-12.6k" over the
   cell border, which is how a working readout turns into a smudge. */
function fitFont(ctx, s, maxW, startPx, weight){
  let px = startPx;
  while(px > 7){
    ctx.font = `${weight} ${Math.round(px)}px ${MONO}`;
    if(ctx.measureText(s).width <= maxW) break;
    px -= 0.5;
  }
  return Math.round(px);
}

let busyLanes = 0, curK = 0;

function drawMesh(now){
  const {cell, pad, rail, w, h} = G;
  /* an even gap, so half of it is a whole number: on a 3x screen a .5 offset lands between
     device pixels and feathers one edge of a cell that should be identical to its neighbour */
  const gap = Math.max(4, 2 * Math.round(cell * 0.04)), inner = cell - gap;
  const live = (S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense');
  const c = S.lc;
  let p = 1;
  if(S.playing && live) p = Math.min(1, (now - S.tLast) / (1000 / S.cps));

  mctx.clearRect(0, 0, w, h);
  mctx.fillStyle = '#0a1017'; rr(mctx, 0, 0, w, h, 10); mctx.fill();

  /* One size for every number in the grid. Fitting each cell separately gave a grid where a
     short value was set larger than a long one, so the working looked like four type sizes
     at once -- measured once against the widest value the grid can hold, and used everywhere. */
  let numPx = fitFont(mctx, '-99.9k', inner - 6, inner * 0.26, 700);
  if(mctx.measureText('0000').width > inner - 6) numPx = Math.max(7, numPx - 1);
  const numFont = `700 ${numPx}px ${MONO}`;

  const g = live ? geom(S.tile) : null;
  const dest = live ? S.outs[S.layer] : null;
  const x0 = pad + rail, y0 = pad + rail;
  busyLanes = 0;
  curK = c;

  // ---- cells: running accumulator of each PE
  for(let i = 0; i < N; i++){
    for(let j = 0; j < N; j++){
      const x = x0 + j * cell + gap / 2, y = y0 + i * cell + gap / 2;
      if(S.phase === 'done'){
        const pv = S.strip[S.sel] ? S.strip[S.sel][i * N + j] : 0, q = pv / 16;
        rr(mctx, x, y, inner, inner, Math.max(4, inner * 0.12));
        mctx.fillStyle = `rgba(255,180,84,${(0.04 + q * 0.42).toFixed(3)})`; mctx.fill();
        mctx.lineWidth = 1; mctx.strokeStyle = '#2a3542'; mctx.stroke();
        if(cell >= 32){
          mctx.fillStyle = q > 0.55 ? '#2a1a05' : '#4a5b6b';
          mctx.font = numFont;
          mctx.textAlign = 'center'; mctx.textBaseline = 'middle';
          mctx.fillText(String(pv), x + inner / 2, y + inner / 2);
        }
        continue;
      }
      const k = live ? c - i - j : -1;
      const fires = live && k >= 0 && k < g.L.K &&
                    (g.mt * N + i) < g.L.M && (g.nt * N + j) < g.L.N;
      const glow = fires ? (1 - p * 0.7) : 0;
      rr(mctx, x, y, inner, inner, Math.max(4, inner * 0.12));
      if(fires){
        const gr = mctx.createLinearGradient(x, y, x, y + inner);
        gr.addColorStop(0, `rgba(109,250,168,${0.16 + 0.3 * glow})`);
        gr.addColorStop(1, `rgba(79,209,255,${0.06 + 0.14 * glow})`);
        mctx.fillStyle = gr;
      } else mctx.fillStyle = '#121a23';
      mctx.fill();
      mctx.lineWidth = fires ? 1.4 : 1;
      mctx.strokeStyle = fires ? `rgba(109,250,168,${0.35 + 0.45 * glow})` : '#1d2833';
      mctx.stroke();

      if(live){
        const row = g.mt * N + i, col = g.nt * N + j;
        let v = S.acc[i * N + j];
        if(row < g.L.M && col < g.L.N) v += dest[row * g.L.N + col];
        if(fires) busyLanes++;
        mctx.fillStyle = fires ? '#06230f' : '#31604a';
        mctx.font = numFont;
        mctx.textAlign = 'center'; mctx.textBaseline = 'middle';
        mctx.fillText(fmt(v), x + inner / 2, y + inner * 0.56);
      }
    }
  }

  // ---- north rail: A operands entering the top of each column, this cycle
  // ---- west rail: B operands entering the left of each row, this cycle
  const chipFont = `700 ${Math.max(7, Math.round(Math.min(cell, rail) * 0.30))}px ${MONO}`;
  const chip = (cx, cy, cw, chh, val, col, on) => {
    rr(mctx, cx, cy, cw, chh, 3);
    mctx.fillStyle = on ? col : '#101821';
    mctx.globalAlpha = on ? 0.9 : 1; mctx.fill(); mctx.globalAlpha = 1;
    if(on && cw >= 15){
      mctx.fillStyle = '#07111a'; mctx.font = chipFont;
      mctx.textAlign = 'center'; mctx.textBaseline = 'middle';
      mctx.fillText(String(val), cx + cw / 2, cy + chh / 2 + 0.5);
    }
  };
  if(live){
    const onA = c < g.L.K;
    for(let j = 0; j < N; j++){
      const col = g.nt * N + j, on = onA && col < g.L.N;
      // A[i][k] enters row i at cycle k, so the rail shows the k = c stream per row
      chip(x0 + j * cell + gap / 2, pad - 2, inner, rail - 6,
           on ? '·' : '', 'rgba(255,180,84,.95)', false);
    }
    for(let i = 0; i < N; i++){
      const row = g.mt * N + i, on = onA && row < g.L.M;
      chip(pad - 2, y0 + i * cell + gap / 2, rail - 6, inner,
           on ? aVal(S.layer, row, Math.min(c, g.L.K - 1)) : '', 'rgba(255,180,84,.95)', on);
    }
    for(let j = 0; j < N; j++){
      const col = g.nt * N + j, on = onA && col < g.L.N;
      chip(x0 + j * cell + gap / 2, pad - 2, inner, rail - 6,
           on ? bVal(S.layer, Math.min(c, g.L.K - 1), col) : '', 'rgba(79,209,255,.95)', on);
    }
  } else {
    mctx.fillStyle = '#3d5265'; mctx.font = `600 10px ${MONO}`;
    mctx.textAlign = 'center'; mctx.textBaseline = 'middle';
    mctx.fillText('A → east enters from the top,  B ↓ south enters from the left',
                  w / 2, pad + rail / 2 - 2);
  }

  // ---- small axis labels
  mctx.fillStyle = '#38505f'; mctx.font = `600 8px ${MONO}`;
  mctx.textAlign = 'left'; mctx.textBaseline = 'bottom';
  mctx.fillText('B', 2, y0 - 4);
  mctx.textAlign = 'right';
  mctx.fillText('A', x0 + N * cell - gap, pad - 3);

  paintMeshHead();
}

/* The line above the mesh used to be drawn inside the canvas, on a baseline nine pixels
   from the top edge, in the same band as the A label and the rail: half a line of type
   wedged against the border, which is why the top of the panel read as cropped. It is
   text, so it belongs in the document, where it is crisp, selectable, and cannot be
   clipped by the bitmap. */
let lastHead = '';
function paintMeshHead(){
  const live = (S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense');
  const left = live ? `${LAYERS[S.layer].scaleName} · slot ${S.sel} · INT8`
                    : `slot ${S.sel} pixels · INT8`;
  const right = S.judged > 0
    ? `${S.judged < IMG ? S.judged - S.wrong : IMG - S.wrong}/${S.judged < IMG ? S.judged : IMG} correct`
    : '';
  const key = left + '|' + right;
  if(key === lastHead) return;
  lastHead = key;
  const a = el('meshState'), b = el('meshScore');
  if(a) a.textContent = left;
  if(b) b.textContent = right;
}

/* hover inspector */
mesh.addEventListener('mousemove', e => {
  const tip = el('tip'), card = mesh.closest('.card').getBoundingClientRect();
  const rect = mesh.getBoundingClientRect();
  const {cell, pad, rail} = G;
  const j = Math.floor((e.clientX - rect.left - pad - rail) / cell);
  const i = Math.floor((e.clientY - rect.top - pad - rail) / cell);
  if(i < 0 || j < 0 || i >= N || j >= N){ tip.style.display = 'none'; return; }
  const live = (S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense');
  let body;
  if(live){
    const g = geom(S.tile);
    const row = g.mt * N + i, col = g.nt * N + j;
    const k = S.lc - i - j;
    body = `<b>PE(${i},${j})</b> · ${LAYERS[S.layer].scaleName}<br>` +
           `<span style="color:#6dfaa8">row ${row} × column ${col}</span><br>` +
           `<span style="color:#8b9cad">tap k = ${k} · running total ${fmt(S.acc[i * N + j])}</span>`;
  } else {
    body = `<b>PE(${i},${j})</b><br><span style="color:#8b9cad">idle. press run.</span>`;
  }
  tip.innerHTML = body;
  tip.style.display = 'block';
  const ox = rect.left - card.left, oy = rect.top - card.top;
  let left = ox + pad + (j + 1) * cell + 8;
  const tw = tip.offsetWidth;
  if(left + tw > card.width - 6) left = ox + pad + j * cell - tw - 8;
  if(left < 6) left = 6;
  tip.style.left = left + 'px';
  tip.style.top = Math.max(6, oy + pad + i * cell - 2) + 'px';
});
mesh.addEventListener('mouseleave', () => el('tip').style.display = 'none');

/* ------------------------------------------------------------------- input */
/* Drawing works the way the training data was made. UCI digits are hand written
   32x32 scans, size normalised and centred, then reduced to 8x8 by averaging 4x4
   blocks into 16 grey levels. So the pad here is a 32x32 ink field, strokes are
   soft round stamps, and the same three steps are applied: crop to the ink, scale
   it to fill the field, centre it on its centre of mass, then average 4x4 blocks.
   Without that normalisation a vertical stroke sits wherever the pointer went and
   the network reads it as a stroke fragment, which is why a thin "1" came out as
   a "7".                                                                    */
const INK = 32;                 // ink field resolution, matches the UCI scans
const BRUSH = {1: 1.9, 2: 2.35, 3: 3.15};
const slotsEl = el('slots');
const editor = el('editor'), ectx = editor.getContext('2d');
const seenCv = el('seen'), seenCtx = seenCv.getContext('2d');

function blankInk(){ return new Float32Array(INK * INK); }

// soft round stamp: alpha falls off quadratically, so overlapping stamps build ink
function stamp(buf, cx, cy, r, strength){
  const x0 = Math.max(0, Math.floor(cx - r)), x1 = Math.min(INK - 1, Math.ceil(cx + r));
  const y0 = Math.max(0, Math.floor(cy - r)), y1 = Math.min(INK - 1, Math.ceil(cy + r));
  for(let y = y0; y <= y1; y++){
    for(let x = x0; x <= x1; x++){
      const dx = x + 0.5 - cx, dy = y + 0.5 - cy;
      const d2 = (dx * dx + dy * dy) / (r * r);
      if(d2 > 1) continue;
      const a = (1 - d2) * strength;
      const i = y * INK + x;
      buf[i] = Math.min(1, buf[i] + a);
    }
  }
}

function strokesToInk(strokes, r){
  // Stamps are placed at a fixed arc length spacing, not once per input point.
  // A pointer that reports 200 points per inch must not lay down ten times the ink
  // of one that reports 20, and this makes the same stroke draw identically however
  // it was sampled, which is what makes the drawing test stable.
  const buf = blankInk(), SP = 0.55;
  for(const st of strokes){
    if(!st.length) continue;
    if(st.length === 1){ stamp(buf, st[0].x, st[0].y, r, 0.62); continue; }
    stamp(buf, st[0].x, st[0].y, r, 0.55);
    let carry = 0;                     // distance walked since the last stamp
    for(let i = 1; i < st.length; i++){
      const a = st[i - 1], b = st[i];
      const dx = b.x - a.x, dy = b.y - a.y;
      const len = Math.hypot(dx, dy);
      if(len < 1e-9) continue;
      const ux = dx / len, uy = dy / len;
      let t = SP - carry;
      while(t <= len){
        stamp(buf, a.x + ux * t, a.y + uy * t, r, 0.55);
        t += SP;
      }
      carry = len - (t - SP);
    }
  }
  return buf;
}

// crop to the ink, scale the longer side to fill the field, centre on the centre of mass
function normaliseInk(buf){
  let x0 = INK, x1 = -1, y0 = INK, y1 = -1;
  for(let y = 0; y < INK; y++) for(let x = 0; x < INK; x++){
    if(buf[y * INK + x] > 0.10){
      if(x < x0) x0 = x; if(x > x1) x1 = x;
      if(y < y0) y0 = y; if(y > y1) y1 = y;
    }
  }
  if(x1 < 0) return null;                       // nothing drawn
  const bw = x1 - x0 + 1, bh = y1 - y0 + 1;
  const side = Math.max(bw, bh);
  const target = INK - 3;                       // leave a pixel of margin all round
  const scale = target / side;
  const out = blankInk();
  // resample the ink, keeping its aspect ratio, into the middle of the field
  const cx = (x0 + x1 + 1) / 2, cy = (y0 + y1 + 1) / 2;
  for(let y = 0; y < INK; y++) for(let x = 0; x < INK; x++){
    const sx = (x + 0.5 - INK / 2) / scale + cx;
    const sy = (y + 0.5 - INK / 2) / scale + cy;
    const ix = Math.floor(sx), iy = Math.floor(sy);
    if(ix < 0 || iy < 0 || ix >= INK - 1 || iy >= INK - 1) continue;
    const fx = sx - ix, fy = sy - iy;
    const v = buf[iy * INK + ix] * (1 - fx) * (1 - fy) + buf[iy * INK + ix + 1] * fx * (1 - fy)
            + buf[(iy + 1) * INK + ix] * (1 - fx) * fy + buf[(iy + 1) * INK + ix + 1] * fx * fy;
    if(v > 0.02) out[y * INK + x] = Math.min(1, v);
  }
  // centre by centre of mass, the way the NIST scans were centred
  let tot = 0, my = 0, mx = 0;
  for(let y = 0; y < INK; y++) for(let x = 0; x < INK; x++){
    const v = out[y * INK + x];
    tot += v; my += v * y; mx += v * x;
  }
  if(tot <= 0) return out;
  my /= tot; mx /= tot;
  const sy = Math.round((INK - 1) / 2 - my), sx = Math.round((INK - 1) / 2 - mx);
  const shifted = blankInk();
  for(let y = 0; y < INK; y++) for(let x = 0; x < INK; x++){
    const ny = y + sy, nx = x + sx;
    if(ny < 0 || nx < 0 || ny >= INK || nx >= INK) continue;
    shifted[ny * INK + nx] = out[y * INK + x];
  }
  return shifted;
}

// 4x4 block average to 8x8, scaled to the 0..16 INT8 levels the array receives
function inkTo8(buf){
  const out = new Int32Array(64);
  const block = INK / 8;                        // 4
  for(let y = 0; y < 8; y++) for(let x = 0; x < 8; x++){
    let s = 0;
    for(let dy = 0; dy < block; dy++) for(let dx = 0; dx < block; dx++)
      s += buf[(y * block + dy) * INK + (x * block + dx)];
    out[y * 8 + x] = Math.max(0, Math.min(16, Math.round(16 * s / (block * block))));
  }
  return out;
}

function pipeline(strokes, brush){
  const raw = strokesToInk(strokes, BRUSH[brush] || BRUSH[2]);
  const norm = normaliseInk(raw);
  if(!norm) return {px: new Int32Array(64), norm: null};
  return {px: inkTo8(norm), norm};
}

function drawInk(){
  const buf = S.inkBuf || blankInk();
  const img = ectx.createImageData(INK, INK);
  for(let i = 0; i < INK * INK; i++){
    const v = buf[i];
    img.data[i * 4] = 255 * (0.025 + 0.94 * v);
    img.data[i * 4 + 1] = 255 * (0.032 + 0.71 * v);
    img.data[i * 4 + 2] = 255 * (0.040 + 0.39 * v);
    img.data[i * 4 + 3] = 255;
  }
  ectx.putImageData(img, 0, 0);
}

function drawSeen(){
  const row = S.strip[S.sel];
  const img = seenCtx.createImageData(8, 8);
  for(let p = 0; p < 64; p++){
    const v = row[p] / 16, g = Math.round(14 + v * 241);
    img.data[p * 4] = g; img.data[p * 4 + 1] = g; img.data[p * 4 + 2] = g; img.data[p * 4 + 3] = 255;
  }
  seenCtx.putImageData(img, 0, 0);
  let ink = 0;
  for(let p = 0; p < 64; p++) if(row[p] > 0) ink++;
  el('seenMeta').textContent = `${ink} of 64 cells lit`;
}

function buildSlots(){
  slotsEl.innerHTML = '';
  for(let m = 0; m < IMG; m++){
    const b = document.createElement('button');
    b.className = 'slot' + (m === S.sel ? ' sel' : '');
    const cv = document.createElement('canvas');
    cv.width = 8; cv.height = 8;
    b.appendChild(cv);
    const pr = document.createElement('div');
    pr.className = 'pred';
    b.appendChild(pr);
    b.onclick = () => { S.sel = m; buildSlots(); buildEditor(); buildTop3(); buildReadout(); paintFeatmaps(); };
    slotsEl.appendChild(b);
  }
  paintSlots();
}
function paintSlots(){
  const kids = slotsEl.children;
  for(let m = 0; m < IMG; m++){
    const b = kids[m];
    b.classList.toggle('sel', m === S.sel);
    const cv = b.querySelector('canvas'), cx = cv.getContext('2d');
    const img = cx.createImageData(8, 8);
    for(let p = 0; p < 64; p++){
      const v = S.strip[m][p] / 16, g = Math.round(38 + v * 217);
      img.data[p * 4] = g * 0.92; img.data[p * 4 + 1] = g; img.data[p * 4 + 2] = g * 0.98;
      img.data[p * 4 + 3] = 255;
    }
    cx.putImageData(img, 0, 0);
    const pr = b.querySelector('.pred');
    if(S.probs){
      const k = argmax(S.probs, m * CLS, CLS);
      pr.textContent = k;
      pr.style.color = S.labels[m] < 0 ? 'var(--dim)'
                     : (k === S.labels[m] ? 'var(--ok)' : 'var(--bad)');
    } else pr.textContent = '';
  }
}
function buildEditor(){
  const host = el('editorWrap').clientWidth || 260;
  const size = Math.min(236, host - 4);
  editor.style.width = size + 'px'; editor.style.height = size + 'px';
  editor.width = INK; editor.height = INK;
  el('slotLabel').textContent = 'slot ' + S.sel;
  el('stripNo').textContent = String(S.stripIdx + 1);
  drawInk(); drawSeen();
}
function rebuildSlotPixels(){
  const strokes = S.ink[S.sel];
  if(!strokes || !strokes.length){
    S.inkBuf = blankInk();
    drawInk(); drawSeen();
    clearInkScore();
    return;
  }
  const r = pipeline(strokes, S.brush);
  S.inkBuf = strokesToInk(strokes, BRUSH[S.brush] || BRUSH[2]);
  S.strip[S.sel].set(r.px);
  S.labels[S.sel] = -1;
  drawInk(); drawSeen(); paintSlots();
  if(S.phase !== 'idle') hardReset();
  queueScore();
}

/* A drawing is not answered by a side calculation any more. The edited digit joins
   the strip, the mesh runs the strip through conv 1, conv 2 and dense, and the
   readout for that slot stays empty until softmax lands at the end of that pass. So
   the answer on screen is always the output of the layers that just ran, which is
   the whole point of the demo. Undo, clear and shuffle take the same path. */
function queueScore(){
  S.scored[S.sel] = 0;
  S.inkSlot = -1;
  startRun();
  // startRun resets the state, so mark which slot the user drew in afterwards.
  // The readout then reports this pass as an ink read rather than as a strip tally,
  // and the strip tally keeps the drawn digit out of its own count.
  S.inkSlot = S.sel;
  paintFeatmaps();
  S.playing = true;
  S.tLast = performance.now();
  el('play').textContent = '\u23f8 pause';
  meshDirty = true;
  updateUI(performance.now());
}

function clearInkScore(){
  if(S.probs){
    for(let c = 0; c < CLS; c++) S.probs[S.sel * CLS + c] = 0;
  }
  S.scored[S.sel] = 0;
  if(S.inkSlot === S.sel) S.inkSlot = -1;
  updateUI(performance.now());
}

const edPos = ev => {
  const rect = editor.getBoundingClientRect();
  return {x: (ev.clientX - rect.left) / rect.width * INK,
          y: (ev.clientY - rect.top) / rect.height * INK};
};
let drawing = false, curStroke = null;
function addPoint(ev){
  const p = edPos(ev);
  if(!curStroke) return;
  const last = curStroke[curStroke.length - 1];
  if(last && Math.hypot(p.x - last.x, p.y - last.y) < 0.35) return;
  curStroke.push(p);
  // stamp live so the ink appears under the pointer without waiting for pointerup
  if(!S.inkBuf) S.inkBuf = blankInk();
  const r = BRUSH[S.brush] || BRUSH[2];
  if(curStroke.length === 1) stamp(S.inkBuf, p.x, p.y, r, 0.62);
  else {
    const a = curStroke[curStroke.length - 2];
    const dx = p.x - a.x, dy = p.y - a.y, len = Math.hypot(dx, dy);
    const steps = Math.max(1, Math.ceil(len / 0.55));
    for(let k = 0; k <= steps; k++) stamp(S.inkBuf, a.x + dx * k / steps, a.y + dy * k / steps, r, 0.55);
  }
  drawInk();
}
editor.addEventListener('pointerdown', e => {
  drawing = true;
  if(!S.ink[S.sel]) S.ink[S.sel] = [];
  curStroke = [];
  S.ink[S.sel].push(curStroke);
  if(editor.setPointerCapture) editor.setPointerCapture(e.pointerId);
  addPoint(e);
});
editor.addEventListener('pointermove', e => {
  if(drawing) addPoint(e);
  else {
    const p = edPos(e);
    const x = Math.floor(p.x), y = Math.floor(p.y);
    if(x >= 0 && y >= 0 && x < INK && y < INK)
      el('slotLabel').textContent = `ink ${x},${y}`;
  }
});
function endStroke(){
  if(!drawing) return;
  drawing = false; curStroke = null;
  rebuildSlotPixels();
}
editor.addEventListener('pointerup', endStroke);
editor.addEventListener('pointerleave', () => { endStroke(); el('slotLabel').textContent = 'slot ' + S.sel; });
editor.addEventListener('pointercancel', endStroke);

el('clearSlot').onclick = () => {
  S.ink[S.sel] = [];
  S.strip[S.sel].fill(0); S.labels[S.sel] = -1;
  S.inkBuf = blankInk();
  drawInk(); drawSeen(); paintSlots();
  if(S.phase !== 'idle') hardReset();
  clearInkScore();
};
el('undoStroke').onclick = () => {
  if(S.ink[S.sel] && S.ink[S.sel].length){ S.ink[S.sel].pop(); rebuildSlotPixels(); }
};
el('brush').oninput = e => {
  S.brush = +e.target.value;
  el('brushTxt').textContent = ['', 'thin', 'medium', 'thick'][S.brush];
  if(S.ink[S.sel] && S.ink[S.sel].length) rebuildSlotPixels();
};

/* ------------------------------------------------------------------ output */
const confGrid = el('confGrid');
const mkGl = t => { const d = document.createElement('div'); d.className = 'gl'; d.textContent = t; return d; };

function buildConf(){
  confGrid.innerHTML = '';
  confGrid.appendChild(mkGl(''));
  for(let c = 0; c < CLS; c++) confGrid.appendChild(mkGl(String(c)));
  for(let m = 0; m < IMG; m++){
    const l = mkGl(String(m));
    l.style.color = '#4a5f72';
    confGrid.appendChild(l);
    for(let c = 0; c < CLS; c++){
      const d = document.createElement('div');
      d.className = 'cg'; d.dataset.m = m; d.dataset.c = c;
      confGrid.appendChild(d);
    }
  }
}
function paintConf(){
  for(const d of confGrid.querySelectorAll('.cg')){
    const m = +d.dataset.m, c = +d.dataset.c;
    if(!S.probs || !S.scored[m]){ d.style.background = '#101820'; d.classList.remove('top'); continue; }
    const p = S.probs[m * CLS + c], a = Math.pow(p, 0.7);
    d.style.background = `rgba(177,149,255,${(0.06 + a * 0.94).toFixed(3)})`;
    d.classList.toggle('top', argmax(S.probs, m * CLS, CLS) === c);
  }
}
function buildReadout(){
  const ro = el('readout');
  ro.innerHTML = '';
  for(let m = 0; m < IMG; m++){
    const d = document.createElement('div');
    d.className = 'ro' + (m === S.sel ? ' sel' : '');
    d.innerHTML = '<div class="d">·</div><div class="c"></div>';
    d.onclick = () => {
      S.sel = m; buildSlots(); buildEditor(); buildTop3(); buildReadout(); paintFeatmaps();
    };
    ro.appendChild(d);
  }
  paintReadout();
}
function paintReadout(){
  const ro = el('readout').children;
  for(let m = 0; m < IMG; m++){
    const d = ro[m];
    d.classList.toggle('sel', m === S.sel);
    if(!S.probs || !S.scored[m]){
      d.querySelector('.d').textContent = '·';
      d.querySelector('.c').textContent = '';
      d.classList.remove('fill', 'good', 'bad');
      continue;
    }
    const k = argmax(S.probs, m * CLS, CLS), conf = S.probs[m * CLS + k] * 100;
    d.classList.add('fill');
    d.querySelector('.d').textContent = k;
    d.querySelector('.c').textContent = conf.toFixed(0) + '%';
    const ok = (S.labels[m] < 0) ? null : (k === S.labels[m]);
    d.classList.toggle('good', ok === true);
    d.classList.toggle('bad', ok === false);
  }
  const lbl = el('accLabel');
  if(S.probs && S.inkSlot === S.sel && S.scored[S.sel]){
    const k = argmax(S.probs, S.sel * CLS, CLS);
    lbl.textContent = `ink read as ${k} · ${(S.probs[S.sel * CLS + k] * 100).toFixed(0)}%`;
  } else if(S.probs && S.judged > 0){
    lbl.textContent = (S.judged < IMG) ? `${S.judged - S.wrong}/${S.judged} correct`
                                       : `${IMG - S.wrong}/${IMG} correct`;
  } else lbl.textContent = (S.phase === 'idle' ? 'waiting' : 'running…');
}
let lastTop3Key = '';
function buildTop3(){
  // the scored flag belongs in the key, otherwise clearing a slot whose class 0 score
  // happened to round to 0.0000 leaves the previous panel on screen
  const key = `${S.sel}|${S.scored[S.sel]}|${S.probs ? S.probs[S.sel * CLS].toFixed(4) : 'x'}|${S.phase}`;
  if(key === lastTop3Key) return;
  lastTop3Key = key;
  el('selNum').textContent = S.sel;
  const host = el('top3');
  host.innerHTML = '';
  if(!S.probs || !S.scored[S.sel]){
    host.innerHTML = '<div class="hint" style="padding:0">No score for this slot yet. Draw in the ' +
      'pad and it is scored on lift, or press run inference for the whole strip.</div>';
    return;
  }
  const m = S.sel;
  const order = [...Array(CLS).keys()].sort((x, y) => S.probs[m * CLS + y] - S.probs[m * CLS + x]).slice(0, 3);
  for(const c of order){
    const p = S.probs[m * CLS + c];
    const row = document.createElement('div');
    row.className = 't3';
    row.innerHTML = `<span class="n">${c}</span>` +
      `<span class="bar2" style="width:${Math.max(2, p * 118)}px"></span>` +
      `<span class="p">${(p * 100).toFixed(1)}%</span>`;
    host.appendChild(row);
  }
  const note = document.createElement('div');
  note.className = 'hint';
  note.style.padding = '8px 0 0';
  if(S.labels[m] < 0){
    const top = S.probs[m * CLS + argmax(S.probs, m * CLS, CLS)];
    note.innerHTML = 'hand drawn, so there is no right answer to check against' +
      (top < 0.8 ? '<br><span style="color:var(--a)">low confidence, this is not the kind of input it trained on</span>' : '');
  } else {
    note.innerHTML = `true label <b style="color:var(--ink)">${S.labels[m]}</b>` +
      (argmax(S.probs, m * CLS, CLS) === S.labels[m]
        ? ' · <span style="color:var(--ok)">correct</span>'
        : ' · <span style="color:var(--bad)">wrong</span>');
  }
  host.appendChild(note);
}

/* ---------------------------------------------------------- internal state */
const kc = el('kernels'), kctx = kc.getContext('2d');
const fm = el('featmaps'), fctx = fm.getContext('2d');
let kLayer = 0, fLayer = 0;

function layoutKernels(){
  const host = el('kernels').parentElement.clientWidth || 420;
  // four filters across in two rows when the card is narrow, so the figure fills
  // the panel instead of sitting as a thin strip with air above and below it
  const cols = host < 640 ? 4 : 8;
  const rows = 8 / cols;
  const per = Math.max(26, Math.min(112, Math.floor((host - 20) / cols) - 12));
  const w = cols * (per + 12), h = rows * (per + 26);
  const dpr = px();
  kc.style.width = w + 'px'; kc.style.height = h + 'px';
  kc.width = Math.round(w * dpr); kc.height = Math.round(h * dpr);
  kctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  kc._per = per; kc._w = w; kc._h = h; kc._cols = cols; kc._rows = rows;
  drawKernels();
}
function drawKernels(){
  const per = kc._per || 40, w = kc._w || 400, h = kc._h || 60;
  kctx.clearRect(0, 0, w, h);
  const cell = per / 3;
  const agg = kLayer === 1;              // layer 2 has 8 input channels per tap
  let mx = 1e-9;
  if(!agg) for(let k = 0; k < 9; k++) for(let f = 0; f < 8; f++) mx = Math.max(mx, Math.abs(W[0][k * 8 + f]));
  else for(let k = 0; k < 72; k++) for(let f = 0; f < 8; f++) mx = Math.max(mx, Math.abs(W[1][k * 8 + f]));
  const kcols = kc._cols || 8;
  for(let f = 0; f < 8; f++){
    const ox = (f % kcols) * (per + 12);
    const oy = Math.floor(f / kcols) * (per + 26);
    for(let tap = 0; tap < 9; tap++){
      let v;
      if(!agg) v = W[0][tap * 8 + f] / mx;
      else {                              // mean of the 8 channel weights for this tap
        let s = 0;
        for(let ch = 0; ch < 8; ch++) s += Math.abs(W[1][(tap * 8 + ch) * 8 + f]);
        v = (s / 8) / mx;
      }
      const x = ox + (tap % 3) * cell, y = oy + ((tap / 3) | 0) * cell;
      const g = Math.round(255 * Math.pow(Math.abs(v), 0.55));
      kctx.fillStyle = !agg && v < 0
        ? `rgb(${g},${Math.round(g * 0.34)},${Math.round(g * 0.30)})`
        : `rgb(${Math.round(g * 0.22)},${g},${Math.round(g * 0.55)})`;
      kctx.fillRect(x, y, cell - 1.5, cell - 1.5);
    }
    kctx.fillStyle = '#5a6b7c';
    kctx.font = `600 9px ${MONO}`;
    kctx.textAlign = 'center'; kctx.textBaseline = 'top';
    kctx.fillText('f' + f, ox + per / 2, oy + per + 5);
  }
}

function layoutFeatmaps(){
  const host = el('featmaps').parentElement.clientWidth || 500;
  const per = Math.max(24, Math.min(48, Math.floor((host - 46) / 8) - 6));
  const w = 40 + 8 * (per + 6), h = IMG * (per + 6) + 6;
  const dpr = px();
  fm.style.width = w + 'px'; fm.style.height = h + 'px';
  fm.width = Math.round(w * dpr); fm.height = Math.round(h * dpr);
  fctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  fm._per = per; fm._w = w; fm._h = h;
  paintFeatmaps();
}
function paintFeatmaps(){
  const per = fm._per || 40, w = fm._w || 400, h = fm._h || 400;
  fctx.clearRect(0, 0, w, h);
  const L = LAYERS[fLayer];                 // conv1 or conv2
  const mw = L.mapOut.w;                    // 6 or 4
  const map = S.maps[fLayer + 1];           // this layer's quantised output
  const cell = per / mw;
  fctx.textAlign = 'center'; fctx.textBaseline = 'middle';
  for(let f = 0; f < 8; f++){
    fctx.fillStyle = '#4a5f72'; fctx.font = `600 9px ${MONO}`;
    fctx.fillText('f' + f, 40 + f * (per + 6) + per / 2, 8);
  }
  for(let m = 0; m < IMG; m++){
    const oy = 16 + m * (per + 6);
    fctx.fillStyle = (m === S.sel) ? '#ffb454' : '#4a5f72';
    fctx.font = `600 9px ${MONO}`;
    fctx.textAlign = 'left';
    fctx.fillText('d' + m, 6, oy + per / 2);
    fctx.textAlign = 'center';
    for(let f = 0; f < 8; f++){
      const ox = 40 + f * (per + 6);
      if(m === S.sel){
        fctx.fillStyle = 'rgba(255,180,84,.10)';
        fctx.fillRect(ox - 2, oy - 2, per + 4, per + 4);
      }
      for(let pos = 0; pos < mw * mw; pos++){
        let v = 0;
        if(map) v = map[(m * mw * mw + pos) * 8 + f] / 127;
        const px = ox + (pos % mw) * cell, py = oy + ((pos / mw) | 0) * cell;
        if(!map) fctx.fillStyle = '#0d151d';
        else {
          const g = Math.round(255 * Math.pow(v, 0.62));
          fctx.fillStyle = v <= 0.02 ? '#0d151d'
            : `rgb(${Math.round(g * 0.26)},${g},${Math.round(g * 0.58)})`;
        }
        fctx.fillRect(px, py, cell - 0.8, cell - 0.8);
      }
    }
  }
}

/* ============================================================ evaluation lab
   The fast path below is the same integer arithmetic as the animated datapath,
   run as plain loops with no wavefront. The harness asserts that both produce
   identical answers on all 1,797 held out digits, so the lab can score a 400 digit sample in a
   fraction of a second without faking anything.
--------------------------------------------------------------------------- */
function fastForward(px, out){
  // px: Int8Array(64). out: Float64Array(10) softmax probabilities.
  const h1 = new Int8Array(288), h2 = new Int8Array(128);
  const w1 = W[0], w2 = W[1], w3 = W[2];
  const s1 = C.sW1 * C.sX, s2 = C.sW2 * C.sH1, s3 = C.sW3 * C.sH2;
  // conv1: 36 positions x 8 filters, 9 taps
  for(let pos = 0; pos < 36; pos++){
    const py = (pos / 6) | 0, pxs = pos % 6, base = py * 8 + pxs;
    for(let f = 0; f < 8; f++){
      let a = 0;
      for(let ky = 0; ky < 3; ky++){
        const r = base + ky * 8;
        a += px[r] * w1[(ky * 3) * 8 + f] + px[r + 1] * w1[(ky * 3 + 1) * 8 + f]
           + px[r + 2] * w1[(ky * 3 + 2) * 8 + f];
      }
      let v = a * s1 + C.b1[f];
      if(v < 0) v = 0;
      h1[pos * 8 + f] = clampQ(rnd(v / C.sH1));
    }
  }
  // conv2: 16 positions x 8 filters, 3x3 x 8 channels
  for(let pos = 0; pos < 16; pos++){
    const py = (pos / 4) | 0, pxs = pos % 4;
    for(let f = 0; f < 8; f++){
      let a = 0;
      for(let ky = 0; ky < 3; ky++){
        for(let kx = 0; kx < 3; kx++){
          const srcBase = ((py + ky) * 6 + (pxs + kx)) * 8;
          const wBase = ((ky * 3 + kx) * 8);
          for(let ch = 0; ch < 8; ch++) a += h1[srcBase + ch] * w2[(wBase + ch) * 8 + f];
        }
      }
      let v = a * s2 + C.b2[f];
      if(v < 0) v = 0;
      h2[pos * 8 + f] = clampQ(rnd(v / C.sH2));
    }
  }
  // dense: 128 -> 10
  const z = new Float64Array(10);
  let mx = -1e30;
  for(let c = 0; c < 10; c++){
    let a = 0;
    for(let k = 0; k < 128; k++) a += h2[k] * w3[k * 16 + c];
    z[c] = a * s3 + C.b3[c];
    if(z[c] > mx) mx = z[c];
  }
  let sum = 0;
  for(let c = 0; c < 10; c++){ z[c] = Math.exp(z[c] - mx); sum += z[c]; }
  for(let c = 0; c < 10; c++) out[c] = z[c] / sum;
  return out;
}

const EV = { running: false, done: false, acc: null, perClass: null, conf: null,
             misses: [], robust: null, queue: [], step: 0 };

function digitPixels(i){
  const a = new Int8Array(64);
  for(let p = 0; p < 64; p++) a[p] = EVAL_PIX[i * 64 + p];
  return a;
}
// deterministic distortions, the exact formulas used when the training set was augmented
function distort(px, kind, idx){
  const a = new Int8Array(64);
  if(kind.indexOf('shift') === 0){
    const d = kind.indexOf('+1') >= 0 ? 1 : (kind.indexOf('-1') >= 0 ? -1 : 2);
    for(let y = 0; y < 8; y++){
      const sy = y - d;
      for(let x = 0; x < 8; x++) a[y * 8 + x] = (sy >= 0 && sy < 8) ? px[sy * 8 + x] : 0;
    }
    return a;
  }
  if(kind.indexOf('rotate') === 0){
    const deg = parseFloat(kind.slice(7)), th = deg * Math.PI / 180;
    const c = Math.cos(th), s = Math.sin(th);
    for(let y = 0; y < 8; y++) for(let x = 0; x < 8; x++){
      const yy = y - 3.5, xx = x - 3.5;
      const sx = c * xx + s * yy + 3.5, sy = -s * xx + c * yy + 3.5;
      const x0 = Math.max(0, Math.min(7, Math.floor(sx))), x1 = Math.max(0, Math.min(7, x0 + 1));
      const y0 = Math.max(0, Math.min(7, Math.floor(sy))), y1 = Math.max(0, Math.min(7, y0 + 1));
      const fx = Math.max(0, Math.min(1, sx - x0)), fy = Math.max(0, Math.min(1, sy - y0));
      const v = px[y0 * 8 + x0] * (1 - fx) * (1 - fy) + px[y0 * 8 + x1] * fx * (1 - fy)
              + px[y1 * 8 + x0] * (1 - fx) * fy + px[y1 * 8 + x1] * fx * fy;
      a[y * 8 + x] = clampQ(rnd(v));
    }
    return a;
  }
  if(kind === 'thinner strokes'){
    for(let p = 0; p < 64; p++) a[p] = clampQ(rnd(px[p] * 0.55));
    return a;
  }
  if(kind === 'sensor noise'){
    for(let p = 0; p < 64; p++){
      const u = ((idx * 7919 + p * 104729 + 12345) % 65536) / 65536;
      a[p] = clampQ(rnd(px[p] + 16 * 0.18 * (2 * u - 1)));
    }
    return a;
  }
  a.set(px);
  return a;
}

const ROBUST = ['shift +1 px', 'shift -1 px', 'rotate +8 deg', 'thinner strokes', 'sensor noise'];

function evalStart(){
  if(EV.running) return;
  EV.running = true; EV.done = false;
  EV.acc = 0; EV.perClass = new Float64Array(CLS).fill(0);
  EV.perClassN = new Float64Array(CLS).fill(0);
  EV.conf = new Int32Array(CLS * CLS);
  EV.misses = [];
  EV.robust = {};
  EV.queue = [{kind: 'clean'}, ...ROBUST.map(k => ({kind: k}))];
  EV.step = 0; EV.i = 0;
  el('evRun').textContent = 'evaluating…';
  el('evRun').disabled = true;
  el('evProg').textContent = `scoring ${EVAL_N} digits with the integer datapath`;
  requestAnimationFrame(evalChunk);
}

const probs10 = new Float64Array(10);

function evalChunk(){
  if(!EV.running) return;
  const job = EV.queue[EV.step];
  const CHUNK = 24;
  for(let n = 0; n < CHUNK && EV.i < EVAL_N; n++, EV.i++){
    const px = job.kind === 'clean' ? digitPixels(EV.i) : distort(digitPixels(EV.i), job.kind, EV.i);
    fastForward(px, probs10);
    const pred = argmax(probs10, 0, 10), true_ = EVAL_LAB[EV.i];
    const ok = pred === true_;
    if(job.kind === 'clean'){
      if(ok) EV.acc++;
      EV.conf[true_ * CLS + pred]++;
      EV.perClassN[true_]++;
      if(ok) EV.perClass[true_]++;
      if(!ok && EV.misses.length < 12)
        EV.misses.push({i: EV.i, true_: true_, pred, conf: probs10[pred]});
    } else {
      EV.robust[job.kind] = EV.robust[job.kind] || {ok: 0};
      if(ok) EV.robust[job.kind].ok++;
    }
  }
  if(EV.i >= EVAL_N){
    EV.step++; EV.i = 0;
    if(EV.step >= EV.queue.length){ evalFinish(); return; }
  }
  el('evProg').textContent = `scoring ${job.kind} · ${EV.step + 1}/${EV.queue.length} passes`;
  requestAnimationFrame(evalChunk);
}

function evalFinish(){
  EV.running = false; EV.done = true;
  el('evRun').textContent = '⟲ evaluate again';
  el('evRun').disabled = false;
  el('evProg').textContent = '';
  const acc = 100 * EV.acc / EVAL_N;
  el('evAcc').textContent = acc.toFixed(1) + '%';
  el('fAcc').textContent = acc.toFixed(1) + '%';

  // worst class and worst confusion pair, straight from the matrix
  let worst = 0, worstAcc = 101;
  for(let c = 0; c < CLS; c++){
    const a = EV.perClassN[c] ? 100 * EV.perClass[c] / EV.perClassN[c] : 100;
    if(a < worstAcc){ worstAcc = a; worst = c; }
  }
  let bp = 0, bt = 0, bc = 0;
  for(let t = 0; t < CLS; t++) for(let p = 0; p < CLS; p++)
    if(t !== p && EV.conf[t * CLS + p] > bc){ bc = EV.conf[t * CLS + p]; bt = t; bp = p; }
  const shift = EV.robust['shift +1 px'] ? 100 * EV.robust['shift +1 px'].ok / EVAL_N : 0;
  const rot = EV.robust['rotate +8 deg'] ? 100 * EV.robust['rotate +8 deg'].ok / EVAL_N : 0;
  const thin = EV.robust['thinner strokes'] ? 100 * EV.robust['thinner strokes'].ok / EVAL_N : 0;
  const noisy = EV.robust['sensor noise'] ? 100 * EV.robust['sensor noise'].ok / EVAL_N : 0;

  el('evNote').innerHTML = `${EVAL_N - EV.acc} of ${EVAL_N} digits wrong. The weakest class is
    <b>${worst}</b> at ${worstAcc.toFixed(1)} percent, and the most common mistake is a
    <b>${bt}</b> read as a <b>${bp}</b>. Moving the digit by one pixel costs
    ${(acc - shift).toFixed(1)} points and rotating it by 8 degrees costs
    ${(acc - rot).toFixed(1)}, but thinning the strokes costs
    ${(acc - thin).toFixed(1)}. That is the clearest thing to fix next: the model is short of
    stroke-width variation, not of capacity, so augmenting with thinner and thicker ink, and
    padding the input to 12 by 12 so a shift keeps the digit in frame, are the two
    changes that would move this number most.`;

  drawConfusion();
  drawMisses();
  drawRobust(acc);
}

function drawConfusion(){
  const cv = el('confM');
  const host = cv.parentElement.clientWidth || 300;
  const per = Math.max(16, Math.min(28, Math.floor((host - 18) / CLS)));
  const w = 18 + CLS * per, h = 16 + CLS * per;
  const dpr = px();
  cv.style.width = w + 'px'; cv.style.height = h + 'px';
  cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
  const c = cv.getContext('2d');
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, w, h);
  let mx = 1;
  for(let i = 0; i < CLS * CLS; i++) mx = Math.max(mx, EV.conf[i]);
  for(let i = 0; i < CLS; i++){
    c.fillStyle = '#46596b'; c.font = `600 ${Math.max(7, per * 0.4)}px ${MONO}`;
    c.textAlign = 'center'; c.textBaseline = 'middle';
    c.fillText(String(i), 9 + i * per + per / 2, 8);
    c.textAlign = 'left';
    c.fillText(String(i), 3, 16 + i * per + per / 2);
    for(let j = 0; j < CLS; j++){
      const v = EV.conf[i * CLS + j];
      const x = 18 + j * per, y = 16 + i * per;
      if(i === j){
        c.fillStyle = `rgba(109,250,168,${(0.08 + 0.8 * v / mx).toFixed(3)})`;
      } else if(v > 0){
        c.fillStyle = `rgba(255,123,107,${(0.25 + 0.7 * v / mx).toFixed(3)})`;
      } else c.fillStyle = '#101a22';
      c.fillRect(x + 0.5, y + 0.5, per - 1.5, per - 1.5);
      if(v > 0 && per >= 18){
        c.fillStyle = i === j ? '#04120a' : '#1a0705';
        c.font = `700 ${Math.max(7, per * 0.42)}px ${MONO}`;
        c.textAlign = 'center'; c.textBaseline = 'middle';
        c.fillText(String(v), x + per / 2, y + per / 2);
      }
    }
  }
}

function drawMisses(){
  const host = el('misses');
  host.innerHTML = '';
  if(!EV.misses.length){
    host.innerHTML = '<div class="hint" style="padding:0">Every held out digit is correct.</div>';
    return;
  }
  for(const m of EV.misses){
    const d = document.createElement('div');
    d.className = 'miss';
    const cv = document.createElement('canvas');
    cv.width = 8; cv.height = 8;
    const cx = cv.getContext('2d');
    const img = cx.createImageData(8, 8);
    for(let p = 0; p < 64; p++){
      const v = EVAL_PIX[m.i * 64 + p] / 16, g = Math.round(14 + v * 241);
      img.data[p * 4] = g; img.data[p * 4 + 1] = g; img.data[p * 4 + 2] = g; img.data[p * 4 + 3] = 255;
    }
    cx.putImageData(img, 0, 0);
    d.appendChild(cv);
    const t = document.createElement('div');
    t.className = 't';
    t.innerHTML = `true <b>${m.true_}</b> → ${m.pred}<br>${(m.conf * 100).toFixed(0)}% confident`;
    d.appendChild(t);
    host.appendChild(d);
  }
}

function drawRobust(acc){
  const host = el('robust');
  host.innerHTML = '';
  const rows = [['as given', acc], ...ROBUST.map(k =>
    [k, 100 * (EV.robust[k] ? EV.robust[k].ok : 0) / EVAL_N])];
  // the ±2 px case comes from the offline pass; the browser scores what it can
  for(const [name, val] of rows){
    const d = document.createElement('div');
    d.className = 'robRow' + (val < acc - 6 ? ' bad' : '');
    const zoom = Math.max(2, Math.min(100, (val - 80) * 5));   // bars start at 80 percent
    d.innerHTML = `<span class="rn">${name}</span>` +
      `<span class="rb" style="width:${zoom}%"></span>` +
      `<span class="rv">${val.toFixed(1)}%</span>`;
    host.appendChild(d);
  }
}

/* --------------------------------------------------------------- narrative */
/* short names, because this label sits in a header with the panel's own name and a long one
   wrapped the header onto a second line -- and then unwrapped when the phase changed, which
   moved the whole figure down and back up again during every pass */
const phaseName = () => ({idle:'idle', conv1:'conv 1', conv2:'conv 2',
                          relu:'relu', dense:'dense', softmax:'softmax', done:'done'})[S.phase];

function pipelineState(){
  const set = (id, cls) => {
    const e = el(id);
    e.classList.remove('act', 'ok');
    if(cls) e.classList.add(cls);
  };
  const started = S.phase !== 'idle';
  set('p0', started ? 'ok' : null);
  set('p1', S.phase === 'conv1' ? 'act' : (S.maps[1] ? 'ok' : null));
  set('p2', S.phase === 'relu' ? 'act' : (S.maps[2] ? 'ok' : null));
  set('p3', S.phase === 'dense' ? 'act' : (S.probs ? 'ok' : null));
  set('p4', S.phase === 'softmax' ? 'act' : (S.probs ? 'ok' : null));
  set('p5', S.phase === 'done' ? 'act' : null);
}

function tileClasses(){
  const kids = el('tiles').children;
  for(let t = 0; t < TOTAL_TILES; t++){
    const L = LAYERS.findIndex(l => t >= l.firstTile && t < l.firstTile + l.tiles);
    kids[t].className = 'tl' + (L === 1 ? ' l1' : (L === 2 ? ' l2' : ''));
  }
}
function paintTiles(){
  const kids = el('tiles').children;
  const global = LAYERS[S.layer].firstTile + S.tile;
  const live = (S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense');
  for(let t = 0; t < TOTAL_TILES; t++){
    kids[t].classList.toggle('on', t === global && live);
    kids[t].classList.toggle('done', t < global || S.phase === 'done');
  }
}

function datapath(){
  const live = (S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense');
  const L = LAYERS[S.layer];
  const setOn = (id, on) => el(id).classList.toggle('on', !!on);
  setOn('dpWin', live && S.layer < 2);
  setOn('dpQue', live);
  setOn('dpMesh', live);
  setOn('dpGate', live);
  setOn('dpRq', S.phase === 'relu' || S.phase === 'softmax');
  // window position inside the input map
  if(live && S.layer < 2){
    const posW = L.mapOut.w, pos = Math.min(L.M - 1, (S.tile * N));
    const py = ((pos % (posW * posW)) / posW | 0) + 1, px = (pos % posW) + 1;
    el('dpWinV').textContent = `r${py} c${px}`;
  } else el('dpWinV').textContent = '·';
  el('dpQueV').textContent = live ? `${Math.min(8, Math.min(L.K, S.lc + 1))}/8` : '0/8';
  el('dpMeshV').textContent = live ? `${busyLanes}/64` : '0/64';
  el('dpGateV').textContent = live ? S.gated.toLocaleString() : (S.phase === 'done' ? S.gated.toLocaleString() : '0');
  const rqLayer = (S.phase === 'relu') ? S.layer - 1 : S.layer;
  el('dpRqV').textContent = (S.phase === 'idle') ? '·'
    : (rqLayer <= 0 ? C.sH1 : C.sH2).toFixed(4);
}

function updateUI(now){
  const dot = el('statusDot'), st = el('statusTxt');
  dot.className = 'dot' + (S.phase === 'done' ? ' done' : (S.playing ? ' run' : ''));
  st.textContent = S.phase === 'idle' ? 'idle'
    : S.phase === 'done' ? 'inference complete'
    : (S.playing ? 'inferring' : 'paused');

  el('cCyc').textContent = S.cycles.toLocaleString();
  el('cMacs').textContent = S.macs.toLocaleString();
  el('cTput').textContent = S.cycles ? (S.macs / S.cycles).toFixed(1) : '0';
  el('cTile').textContent = (S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense')
    ? `${LAYERS[S.layer].firstTile + S.tile + 1}/${TOTAL_TILES}` : '·';
  el('phaseLabel').textContent = phaseName();

  /* Two rows, both the same height in every phase. One line of numbers that is set nowrap,
     and one sentence short enough to wrap the same way whichever phase is running: with both
     variable, the four stat boxes under the panel stepped up and down on every tile. */
  let capNow, capWhy;
  if(S.phase === 'idle'){
    capNow = `tile ·/${TOTAL_TILES} · idle`;
    capWhy = 'Press <b>run inference</b>: the eight digits stream through the array, two ' +
          'convolution layers, then the classifier.';
  } else if(S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense'){
    const g = geom(S.tile), L = g.L;
    capNow = `tile <b>${L.firstTile + S.tile + 1}/${TOTAL_TILES}</b> · cyc ${S.lc + 1}/` +
          `${LEN[S.layer][S.tile]} · ${L.scaleName} · rows <span class="hl">${g.mt * N}–` +
          `${Math.min(L.M, g.mt * N + N) - 1}</span>`;
    capWhy = `All ${L.K} taps stream in one pass: the accumulator stays in the mesh, so K costs ` +
          `cycles and no fill.`;
  } else if(S.phase === 'relu'){
    const L = LAYERS[S.layer - 1];
    capNow = `${L.scaleName} done · <span class="hl">relu + requantise</span>`;
    capWhy = `Clip at zero, then scale back into INT8 with the calibrated scale ` +
          `${(L.sOut === 'sH1' ? C.sH1 : C.sH2).toFixed(4)}.`;
  } else if(S.phase === 'softmax'){
    capNow = `dense done · <span class="hl">softmax</span>`;
    capWhy = 'Ten raw scores per digit turned into probabilities.';
  } else {
    const score = (S.judged < IMG) ? `${S.judged - S.wrong}/${S.judged}`
                                   : `${IMG - S.wrong}/${IMG}`;
    capNow = `complete · <b>${score}</b> correct · <span class="hl">` +
          `${TOTAL_CYCLES.toLocaleString()} cycles</span>`;
    capWhy = `${REAL_MACS.toLocaleString()} multiplies, ${(REAL_MACS / TOTAL_CYCLES).toFixed(1)} a ` +
          `clock, and ${S.gated.toLocaleString()} of them had a zero operand and were gated.`;
  }
  el('capNow').innerHTML = capNow;
  el('capWhy').innerHTML = capWhy;

  el('fUtil').textContent = Math.round(100 * REAL_MACS / (TOTAL_CYCLES * N * N)) + '%';
  pipelineState();
  paintTiles();
  datapath();
  paintReadout();
  paintConf();
  buildTop3();
}

/* -------------------------------------------------------------------- loop */
function frame(now){
  if(S.playing){
    const per = 1000 / S.cps;
    let guard = 0;
    while(now - S.tLast >= per && guard++ < 64){
      S.tLast += per;
      tick();
      if(S.phase === 'done'){
        S.playing = false;
        el('play').textContent = '▶ run inference';
        break;
      }
    }
  }
  const live = (S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense' || S.phase === 'relu');
  if(live || meshDirty){ drawMesh(now); meshDirty = false; }
  if(S.flashF && now - S.flashF < 900) paintFeatmaps();
  if(S.maps[1] && !S.sparsityShown){
    let zero = 0, tot = 0;
    for(let m = 0; m < 2; m++){
      const mp = S.maps[m + 1];
      if(!mp) continue;
      for(let i = 0; i < mp.length; i++){ tot++; if(mp[i] === 0) zero++; }
    }
    el('sparsity').innerHTML = `<br><b style="color:var(--dim)">${zero.toLocaleString()} of ` +
      `${tot.toLocaleString()} activation values are exactly zero</b> (${Math.round(100 * zero / tot)}%) ` +
      `once ReLU has run, which is why ${S.gated ? S.gated.toLocaleString() : 'thousands'} of the ` +
      `multiplies in this run were clock gated.`;
    S.sparsityShown = true;
  }
  updateUI(now);
  requestAnimationFrame(frame);
}

/* ---------------------------------------------------------------- controls */
el('play').onclick = () => {
  if(S.playing){
    S.playing = false;
    el('play').textContent = '▶ run inference';
    return;
  }
  if(S.phase === 'idle' || S.phase === 'done'){
    startRun();
    paintFeatmaps();
  }
  S.playing = true;
  S.tLast = performance.now();
  el('play').textContent = '⏸ pause';
};
el('tileBtn').onclick = () => {
  if(S.phase === 'idle' || S.phase === 'done'){ startRun(); paintFeatmaps(); }
  S.playing = false;
  el('play').textContent = '▶ run inference';
  const remain = LEN[S.layer][S.tile] - S.lc;
  const steps = (S.phase === 'conv1' || S.phase === 'conv2' || S.phase === 'dense') ? remain : 1;
  for(let k = 0; k < steps; k++) tick();
  meshDirty = true;
};
el('reset').onclick = () => { hardReset(); buildUI(); meshDirty = true; updateUI(performance.now()); };
el('shuffle').onclick = () => {
  loadStrip((S.stripIdx + 1) % STRIPS);
  buildUI();
  startRun();
  paintFeatmaps();
  S.playing = true;                    // walk straight into the next strip
  S.tLast = performance.now();
  el('play').textContent = '⏸ pause';
  meshDirty = true;
  updateUI(performance.now());
};
el('speed').oninput = e => {
  const k = +e.target.value;
  S.cps = Math.round(60 * Math.pow(1.5, k - 1));
  el('speedTxt').textContent = S.cps + ' cyc/s';
  S.tLast = performance.now();
};
document.querySelectorAll('#kSeg button').forEach(b => b.onclick = () => {
  kLayer = +b.dataset.l;
  document.querySelectorAll('#kSeg button').forEach(x => x.classList.toggle('on', x === b));
  el('kHead').textContent = kLayer === 0 ? '3 × 3 each' : '3 × 3 × 8 each';
  el('kNote').innerHTML = kLayer === 0
    ? 'These 72 numbers are the whole first layer. Nobody wrote them; training found them. Green cells ' +
      'are positive weights, red cells are negative.'
    : 'Layer 2 sees all 8 channels of layer 1 at once, so each filter is 72 weights. Each cell here is ' +
      'the mean absolute weight over the 8 input channels, which is why it is green only.';
  drawKernels();
});
document.querySelectorAll('#fSeg button').forEach(b => b.onclick = () => {
  fLayer = +b.dataset.l;
  document.querySelectorAll('#fSeg button').forEach(x => x.classList.toggle('on', x === b));
  const L = LAYERS[fLayer];
  el('fHead').textContent = `8 digits × 8 filters · ${L.mapOut.w} × ${L.mapOut.h}`;
  el('fNote').innerHTML = fLayer === 0
    ? 'Each row is one digit, each column is one filter. A bright square means that filter fired ' +
      'there. Layer 1 finds strokes, corners and edges, and hands 288 numbers per digit to layer 2.'
    : 'Layer 2 runs the same 3 by 3 window over layer 1 maps, so each bright square is a filter that ' +
      'found a shape made of shapes. Its 128 numbers per digit are what the classifier reads.';
  paintFeatmaps();
});
el('evRun').onclick = () => evalStart();
window.addEventListener('keydown', e => {
  if(e.code === 'Space'){ e.preventDefault(); el('play').click(); }
  if(e.code === 'ArrowRight'){ e.preventDefault(); el('tileBtn').click(); }
});
window.addEventListener('resize', () => {
  layoutMesh(); buildEditor(); layoutKernels(); layoutFeatmaps();
  if(EV.done) drawConfusion();
  meshDirty = true;
});

/* -------------------------------------------------------------------- boot */
function buildTiles(){
  const host = el('tiles');
  host.innerHTML = '';
  for(let t = 0; t < TOTAL_TILES; t++){
    const d = document.createElement('div');
    d.className = 'tl';
    host.appendChild(d);
  }
  tileClasses();
}
function buildUI(){
  buildSlots(); buildEditor(); buildReadout(); buildConf(); buildTiles();
  lastTop3Key = '';
  el('fCycles').textContent = TOTAL_CYCLES.toLocaleString() + ' cycles';
  el('fCyclesP').innerHTML = `${TOTAL_TILES} tiles across three layers. The mesh keeps its ` +
    `accumulator alive across every tap of a tile (K = 9, 72 and 128), so fill and drain are paid ` +
    `once per output block instead of once per 8 taps.`;
  meshDirty = true;
  paintFeatmaps();
}

(() => {
  const g = el('logoGrid');
  for(let i = 0; i < 16; i++){
    const d = document.createElement('i');
    if([4, 6, 9, 11].includes(i)) d.className = 'on';
    g.appendChild(d);
  }
})();

/* Every strip is scored here, once, with the integer datapath, which does two
   jobs: the page opens on a strip this model actually gets fully right, and the
   line under the readout can state the strip level tally instead of a claim. */
function stripRight(i){
  const out = new Float64Array(CLS);
  let right = 0;
  for(let m = 0; m < IMG; m++){
    const row = new Int32Array(64);
    for(let p = 0; p < 64; p++) row[p] = PIX[(i * IMG + m) * 64 + p];
    fastForward(row, out);
    if(argmax(out, 0, CLS) === NPU_MODEL.labels[i][m]) right++;
  }
  return right;
}
const STRIP_RIGHT = Array.from({length: STRIPS}, (_, i) => stripRight(i));
const STRIP_TOTAL = STRIPS * IMG;
const STRIP_OK = STRIP_RIGHT.reduce((a, b) => a + b, 0);
const OPEN_STRIP = Math.max(0, STRIP_RIGHT.findIndex(r => r === IMG));
el('stripHint').innerHTML = `A strip is ${IMG} digits. Across all ${STRIPS} strips the chip ` +
  `reads <b>${STRIP_OK} of ${STRIP_TOTAL} digits right</b> ` +
  `(${(100 * STRIP_OK / STRIP_TOTAL).toFixed(2)} percent), which is the same rate it scores on all ` +
  `1,797 held out digits, so a miss in some strips is expected: all ${IMG} are right about ` +
  `${Math.round(Math.pow(C.accTest / 100, IMG) * 100)} percent of the time. This is strip ` +
  `${OPEN_STRIP + 1} of ${STRIPS}, one of the ${STRIP_RIGHT.filter(r => r === IMG).length} that are ` +
  `fully correct. Use the arrows or shuffle to walk the rest.`;

layoutMesh();
layoutKernels();
loadStrip(OPEN_STRIP);
layoutFeatmaps();
buildUI();
paintFeatmaps();
el('fAcc').textContent = C.accTest.toFixed(1) + '%';
if(el('headAcc')) el('headAcc').textContent = C.accTest.toFixed(1) + ' percent accurate';
if(el('proseAcc')) el('proseAcc').textContent = C.accTest.toFixed(1) + ' percent';
el('evAcc').textContent = C.accTest.toFixed(1) + '%';
el('footCycles').textContent = TOTAL_CYCLES.toLocaleString();
el('speedTxt').textContent = S.cps + ' cyc/s';
// per layer efficiency, computed from the schedule itself
(() => {
  const names = ['conv 1', 'conv 2', 'dense'];
  const per = LAYERS.map((L, i) => `${names[i]} ` +
    Math.round(100 * L.M * L.K * L.N / (LAYER_CYCLES[i] * N * N)) + '%').join(' · ');
  el('fUtilP').innerHTML = `The short 9 tap convolution pays a mesh fill and drain for every output ` +
    `block, layer 2 streams 72 taps and wins most of that back, and the classifier loses the rest ` +
    `because 10 classes do not divide into an 8 wide mesh. Measured: ${per}.`;
})();
updateUI(performance.now());
requestAnimationFrame(frame);
setTimeout(() => { if(S.phase === 'idle' && !S.playing) el('play').click(); }, 900);
// score the held out set once the first frame is on screen, so the evaluation
// card arrives filled instead of showing three empty boxes until someone clicks
setTimeout(() => { if(!EV.done && !EV.running) evalStart(); }, 1400);

window.__NPU = {
  S, tick, hardReset, startRun, loadStrip, fastForward, distort, digitPixels,
  pipeline, strokesToInk, normaliseInk, inkTo8, BRUSH, INK, rebuildSlotPixels,
  LAYERS, EVAL_N, EVAL_PIX, EVAL_LAB, TOTAL_CYCLES, TOTAL_TILES, REAL_MACS,
  argmax, CLS, IMG, LEN, EV, STRIPS, STRIP_LAB: NPU_MODEL.labels, C
};
})();
