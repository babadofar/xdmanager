"use strict";
// Custom oscillator designer. Relies on globals from app.js: $, api, toast.
// DSP_SRC mirrors OSC_C in osc.py — keep them in step so the preview sounds
// like the synth.

const WLEN = 256, LEVELS = 6, MAXHARM = 128;
const TAU = Math.PI * 2;
const COS = new Float32Array(WLEN), SIN = new Float32Array(WLEN);
for (let k = 0; k < WLEN; k++) { COS[k] = Math.cos(TAU * k / WLEN); SIN[k] = Math.sin(TAU * k / WLEN); }

const O = {
  info: null, waves: [], sel: 0, clip: null, hist: [], fut: [],
  ctx: null, node: null, octave: 4, held: new Map(), tables: null,
  p: { shape: 0, warp: 0, warpType: 0, detune: 0, sub: 0, drive: 0, lfoRate: 0.5, lfoInt: 0, volume: 0.5 },
  polling: false, lastBuilt: null,
};

// ---------------------------------------------------------------- DSP (shared with the worklet)
const DSP_SRC = `
const WLEN = ${WLEN}, MAXHARM = ${MAXHARM}, NLEVELS = ${LEVELS};
function tab(t, p) {
  const x = p * WLEN, i0 = Math.floor(x), f = x - i0, i = i0 & (WLEN - 1);
  return t[i] + f * (t[i + 1] - t[i]);
}
function levelFor(w) {
  let top = MAXHARM * w, lv = 0;
  while (top > 0.45 && lv < NLEVELS - 1) { top *= 0.5; lv++; }
  return lv;
}
function scan(T, pos, lv, p) {
  const n = T.length, x = pos * (n - 1);
  let i = Math.floor(x); if (i > n - 2) i = n - 2;
  const f = x - i, a = tab(T[i][lv], p), b = tab(T[i + 1][lv], p);
  return a + f * (b - a);
}
function bend(p, a) {
  const m = 0.5 - 0.48 * a;
  return p < m ? p * (0.5 / m) : 0.5 + (p - m) * (0.5 / (1 - m));
}
function fold(x) {
  x = (x + 1) * 0.25; x -= Math.trunc(x); if (x < 0) x += 1;
  return 1 - 4 * Math.abs(x - 0.5);
}
function voiceS(T, P, pos, w, p) {
  switch (P.warpType) {
    case 1: return scan(T, pos, levelFor(w * (1 + 3 * P.warp)), bend(p, P.warp));
    case 2: { const r = 1 + 7 * P.warp; let q = p * r; q -= Math.floor(q); return scan(T, pos, levelFor(w * r), q); }
    default: return scan(T, pos, levelFor(w), p);
  }
}
function roundAway(x) { return Math.trunc(x + (x < 0 ? -0.5 : 0.5)); }
function shapeOut(P, x) {  // fold/crush quantise/sub handled by callers; drive + output gain here
  if (P.drive > 0) {
    x *= 1 + 4 * P.drive;
    x = x > 3 ? 3 : (x < -3 ? -3 : x);
    x = x * (27 + x * x) / (27 + 9 * x * x);
  }
  x *= 0.8;
  return x > 1 ? 1 : (x < -1 ? -1 : x);
}
// One sample of a voice v = {phi, phi2, phisub, hold, holdN}; advances its phases.
function oscSample(T, P, v, w, pos) {
  const w2 = w * (1 + 0.0175 * P.detune);
  const dmix = P.detune >= 0.1 ? 0.5 : 5 * P.detune;
  let x = voiceS(T, P, pos, w, v.phi);
  if (dmix > 0) x = (1 - dmix) * x + dmix * voiceS(T, P, pos, w2, v.phi2);
  if (P.warpType === 0 && P.warp > 0) x = fold(x * (1 + 4 * P.warp));
  if (P.warpType === 3 && P.warp > 0) {
    const bits = 4096 / (1 + 255 * P.warp * P.warp);
    if (v.holdN === 0) { v.hold = roundAway(x * bits) / bits; v.holdN = 1 + Math.floor(P.warp * P.warp * 40); }
    v.holdN--; x = v.hold;
  }
  x += P.sub * Math.sin(${TAU} * v.phisub);
  v.phi += w; v.phi -= Math.floor(v.phi);
  v.phi2 += w2; v.phi2 -= Math.floor(v.phi2);
  v.phisub += 0.5 * w; v.phisub -= Math.floor(v.phisub);
  return shapeOut(P, x);
}
`;
const DSP = new Function(DSP_SRC + "; return { voiceS, fold, shapeOut, roundAway };")();

const WORKLET_SRC = DSP_SRC + `
class XdOsc extends AudioWorkletProcessor {
  constructor() {
    super();
    this.T = null; this.P = null; this.lfo = 0;
    this.voices = [];
    this.port.onmessage = (e) => {
      const m = e.data;
      if (m.tables) this.T = m.tables;
      if (m.params) this.P = m.params;
      if (m.on !== undefined) {
        let v = this.voices.find((x) => x.note === m.on) ||
                (this.voices.length < 4 ? null : this.voices.reduce((a, b) => (a.age < b.age ? a : b)));
        if (!v) { v = {}; this.voices.push(v); }
        Object.assign(v, { note: m.on, gate: true, env: v.env || 0, age: currentFrame,
                           phi: 0, phi2: 0, phisub: 0, hold: 0, holdN: 0 });
      }
      if (m.off !== undefined) for (const v of this.voices) if (v.note === m.off) v.gate = false;
      if (m.allOff) for (const v of this.voices) v.gate = false;
    };
  }
  process(_in, outputs) {
    const out = outputs[0][0];
    if (!this.T || !this.P) return true;
    const P = this.P, T = this.T, atk = 1 / (0.004 * sampleRate), rel = 1 / (0.15 * sampleRate);
    const lfoInc = P.lfoRate / sampleRate;
    for (let n = 0; n < out.length; n++) {
      this.lfo += lfoInc; this.lfo -= Math.floor(this.lfo);
      const tri = 1 - 4 * Math.abs(this.lfo - 0.5);
      let pos = P.shape + P.lfoInt * tri;
      pos = pos < 0 ? 0 : (pos > 1 ? 1 : pos);
      let s = 0;
      for (const v of this.voices) {
        v.env = v.gate ? Math.min(1, v.env + atk) : Math.max(0, v.env - rel);
        if (v.env <= 0) continue;
        const w = 440 * Math.pow(2, (v.note - 69) / 12) / sampleRate;
        s += v.env * oscSample(T, P, v, w, pos);
      }
      out[n] = s * P.volume * 0.5;
    }
    for (let ch = 1; ch < outputs[0].length; ch++) outputs[0][ch].set(out);
    return true;
  }
}
registerProcessor("xd-osc", XdOsc);
`;

// ---------------------------------------------------------------- band-limiting (mirrors osc.py)
function coefs(wave) {
  const out = [];
  for (let h = 1; h <= MAXHARM; h++) {
    let a = 0, b = 0;
    for (let k = 0; k < WLEN; k++) { const j = (h * k) % WLEN; a += wave[k] * COS[j]; b += wave[k] * SIN[j]; }
    const sc = (h === MAXHARM ? 1 : 2) / WLEN;
    out.push([a * sc, b * sc]);
  }
  return out;
}
function mipLevels(wave) {
  const c = coefs(wave), lv = [];
  let peak = 0;
  for (let L = 0; L < LEVELS; L++) {
    const t = new Float32Array(WLEN + 1), nh = MAXHARM >> L;
    for (let h = 1; h <= nh; h++) {
      const [a, b] = c[h - 1];
      if (Math.abs(a) < 1e-7 && Math.abs(b) < 1e-7) continue;
      for (let k = 0; k < WLEN; k++) { const j = (h * k) % WLEN; t[k] += a * COS[j] + b * SIN[j]; }
    }
    for (let k = 0; k < WLEN; k++) peak = Math.max(peak, Math.abs(t[k]));
    lv.push(t);
  }
  for (const t of lv) {
    if (peak > 1e-9) for (let k = 0; k < WLEN; k++) t[k] /= peak;
    t[WLEN] = t[0];
  }
  return lv;
}

// ---------------------------------------------------------------- wave generators
const ph = (k) => k / WLEN;
const fromFn = (fn) => Float32Array.from({ length: WLEN }, (_, k) => fn(ph(k)));
function additive(amps, phases) {  // amps[h-1]
  const w = new Float32Array(WLEN);
  amps.forEach((a, i) => {
    if (!a) return;
    const h = i + 1, off = phases ? phases[i] : 0;
    for (let k = 0; k < WLEN; k++) w[k] += a * Math.sin(TAU * h * ph(k) + off);
  });
  return normalize(w);
}
function normalize(w) {
  let m = 0, dc = 0;
  for (const x of w) dc += x;
  dc /= w.length;
  for (let k = 0; k < w.length; k++) { w[k] -= dc; m = Math.max(m, Math.abs(w[k])); }
  if (m > 1e-9) for (let k = 0; k < w.length; k++) w[k] /= m;
  return w;
}
function rng(seed) { return () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296); }
const pulse = (d) => fromFn((p) => (p < d ? 1 : -1));
const fm = (I, r = 1) => fromFn((p) => Math.sin(TAU * p + I * Math.sin(TAU * r * p)));
const VOWELS = { A: [730, 1090, 2440], E: [530, 1840, 2480], I: [270, 2290, 3010], O: [570, 840, 2410], U: [300, 870, 2240] };
function formant(v) {
  const F = VOWELS[v], g = [1, 0.5, 0.25], bw = [90, 110, 160];
  return additive(Array.from({ length: 64 }, (_, i) => {
    const f = (i + 1) * 110;
    return F.reduce((s, Fi, j) => s + g[j] * Math.exp(-0.5 * ((f - Fi) / bw[j]) ** 2), 0) + 0.02 / (i + 1);
  }));
}
function organ(bars) {  // drawbar levels 0-8 for 8', 4', 2⅔', 2', 1⅗', 1⅓', 1' (harmonics 1 2 3 4 5 6 8)
  const amps = new Array(8).fill(0);
  [1, 2, 3, 4, 5, 6, 8].forEach((h, i) => (amps[h - 1] = (bars[i] || 0) / 8));
  return additive(amps);
}
function randomSpectrum(seed) {
  const r = rng(seed);
  return additive(Array.from({ length: 48 }, (_, i) => (r() < 0.55 ? r() / Math.sqrt(i + 1) : 0)),
                  Array.from({ length: 48 }, () => r() * TAU));
}
function partialSaw(n) { return additive(Array.from({ length: n }, (_, i) => 1 / (i + 1))); }
function foldedSine(g) { return normalize(fromFn((p) => DSP.fold(g * Math.sin(TAU * p)))); }

const GEN = {
  "Sine": () => fromFn((p) => Math.sin(TAU * p)),
  "Triangle": () => fromFn((p) => 1 - 4 * Math.abs(((p + 0.25) % 1) - 0.5)),
  "Saw": () => fromFn((p) => 1 - 2 * p),
  "Square": () => pulse(0.5),
  "Pulse 25%": () => pulse(0.25),
  "Pulse 10%": () => pulse(0.1),
  "Half sine": () => normalize(fromFn((p) => Math.max(0, Math.sin(TAU * p)))),
  "Abs sine": () => normalize(fromFn((p) => Math.abs(Math.sin(TAU * p)))),
  "Sine + octave": () => additive([1, 0.5]),
  "Sine + fifth": () => additive([1, 0, 0.5]),
  "Organ": () => organ([8, 8, 0, 6, 0, 0, 4]),
  "Vowel A": () => formant("A"), "Vowel E": () => formant("E"), "Vowel I": () => formant("I"),
  "Vowel O": () => formant("O"), "Vowel U": () => formant("U"),
  "FM soft": () => fm(1.2), "FM bright": () => fm(3.5), "FM metallic": () => fm(2.5, 3),
  "Folded sine": () => foldedSine(3),
  "Random spectrum": () => randomSpectrum((Math.random() * 1e9) | 0),
  "Noise cycle": () => { const r = rng((Math.random() * 1e9) | 0); return normalize(Float32Array.from({ length: WLEN }, () => r() * 2 - 1)); },
  "Silence": () => new Float32Array(WLEN),
};

const PRESETS = {
  "Classic: sine → tri → saw → square": () => ["Sine", "Triangle", "Saw", "Square"].map((g) => GEN[g]()),
  "PWM sweep": () => [0.5, 0.35, 0.2, 0.1, 0.04].map(pulse),
  "Vowels A E I O U": () => ["A", "E", "I", "O", "U"].map(formant),
  "FM index sweep": () => [0, 1, 2.2, 3.5, 5, 7].map((I) => fm(I)),
  "FM metallic sweep": () => [0, 1, 2, 3.5, 5].map((I) => fm(I, 3)),
  "Harmonic build-up": () => [1, 2, 4, 8, 24, 96].map(partialSaw),
  "Organ registrations": () => [[8, 0, 0, 0, 0, 0, 0], [8, 8, 8, 0, 0, 0, 0], [8, 8, 0, 6, 0, 0, 4], [8, 8, 8, 8, 8, 8, 8]].map(organ),
  "Sync sweep": () => [1, 1.5, 2.25, 3.5, 5].map((r) => fromFn((p) => Math.sin(TAU * r * p))),
  "Wavefolder": () => [1, 1.8, 2.8, 4, 6].map(foldedSine),
  "Digital chaos": () => [1, 2, 3, 4].map((i) => randomSpectrum(i * 7919 + ((Math.random() * 1e6) | 0))),
};

// ---------------------------------------------------------------- history
function snapshot() { return { name: $("oscName").value, waves: O.waves.map((w) => w.slice()), sel: O.sel }; }
function commit() {  // call *before* a change
  O.hist.push(snapshot()); if (O.hist.length > 60) O.hist.shift();
  O.fut = [];
}
function restore(s) { $("oscName").value = s.name; O.waves = s.waves.map((w) => w.slice()); O.sel = Math.min(s.sel, O.waves.length - 1); changed(); }
function undo() { if (O.hist.length) { O.fut.push(snapshot()); restore(O.hist.pop()); } }
function redo() { if (O.fut.length) { O.hist.push(snapshot()); restore(O.fut.pop()); } }

// ---------------------------------------------------------------- drawing
function cssVar(n) { return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); }
function plot(cv, data, color, opts = {}) {
  const g = cv.getContext("2d"), W = cv.width, H = cv.height, pad = opts.pad ?? 6;
  if (!opts.keep) {
    g.clearRect(0, 0, W, H);
    g.strokeStyle = "#2a2d33"; g.lineWidth = 1;
    g.beginPath(); g.moveTo(0, H / 2); g.lineTo(W, H / 2); g.stroke();
    if (opts.grid) for (let i = 1; i < 4; i++) { g.beginPath(); g.moveTo(W * i / 4, 0); g.lineTo(W * i / 4, H); g.stroke(); }
  }
  g.strokeStyle = color; g.lineWidth = opts.width || 2;
  g.beginPath();
  const n = opts.n || data.length;
  for (let k = 0; k <= n; k++) {
    const v = data[k % n], x = (k / n) * W, y = H / 2 - Math.max(-1, Math.min(1, v)) * (H / 2 - pad);
    k ? g.lineTo(x, y) : g.moveTo(x, y);
  }
  g.stroke();
}

function drawStrip() {
  const strip = $("oscStrip");
  strip.innerHTML = "";
  const accent = cssVar("--accent");
  O.waves.forEach((w, i) => {
    const d = document.createElement("div");
    d.className = "oscThumb" + (i === O.sel ? " on" : "");
    d.innerHTML = `<span class="n">${i + 1}</span><canvas width="160" height="60"></canvas><div class="bar"></div>`;
    plot(d.querySelector("canvas"), w, i === O.sel ? accent : "#9aa0aa", { width: 1.5, pad: 4 });
    d.onclick = () => { O.sel = i; drawAll(); };
    strip.appendChild(d);
  });
  markMorph();
}

function markMorph() {  // highlight the waves the current Shape position is between
  const n = O.waves.length, x = O.p.shape * (n - 1), i = Math.min(Math.floor(x), n - 2), f = x - i;
  document.querySelectorAll(".oscThumb .bar").forEach((b, k) => {
    b.style.opacity = k === i ? (1 - f).toFixed(2) : k === i + 1 ? f.toFixed(2) : 0;
  });
}

function drawWave() {
  $("oscWaveTitle").textContent = `Wave ${O.sel + 1} of ${O.waves.length}`;
  const w = O.waves[O.sel], cv = $("oscWave");
  // faint band-limited version (what the synth plays for high notes) behind the drawn wave
  const bl = O.tables && O.tables[O.sel] ? O.tables[O.sel][3] : null;
  plot(cv, w, cssVar("--accent"), { grid: true });
  if (bl) plot(cv, bl, "#4a8cff66", { keep: true, width: 1.5, n: WLEN });
}

function drawHarm() {
  const cv = $("oscHarm"), g = cv.getContext("2d"), W = cv.width, H = cv.height, N = 64, bw = W / N;
  const c = coefs(O.waves[O.sel]);
  g.clearRect(0, 0, W, H);
  for (let h = 1; h <= N; h++) {
    const [a, b] = c[h - 1], m = Math.min(1, Math.hypot(a, b));
    const bh = Math.sqrt(m) * (H - 14);  // sqrt so quiet overtones stay visible
    g.fillStyle = h % 2 ? "#f0a030" : "#c07a20";
    g.fillRect((h - 1) * bw + 1, H - 12 - bh, bw - 2, bh);
    if (h === 1 || h % 8 === 0) { g.fillStyle = "#7d828c"; g.font = "9px sans-serif"; g.fillText(h, (h - 1) * bw + 1, H - 2); }
  }
}

function drawScope() {
  // one cycle of the morphed + warped output at the current Shape position
  if (!O.tables) return;
  const P = O.p, out = new Float32Array(WLEN), v = { hold: 0, holdN: 0 };
  const bits = 4096 / (1 + 255 * P.warp * P.warp);
  for (let k = 0; k < WLEN; k++) {
    let x = DSP.voiceS(O.tables, P, P.shape, 0.0005, k / WLEN);
    if (P.warpType === 0 && P.warp > 0) x = DSP.fold(x * (1 + 4 * P.warp));
    if (P.warpType === 3 && P.warp > 0) {
      if (v.holdN === 0) { v.hold = DSP.roundAway(x * bits) / bits; v.holdN = Math.max(1, Math.round((1 + Math.floor(P.warp * P.warp * 40)) / 4)); }
      v.holdN--; x = v.hold;
    }
    out[k] = DSP.shapeOut(P, x) / 0.8;
  }
  plot($("oscScope"), out, "#4a8cff", { grid: true });
}

function drawAll() { drawStrip(); drawWave(); drawHarm(); drawScope(); }

// ---------------------------------------------------------------- editing
let tablesTimer = null;
function changed() {  // waves changed: rebuild band-limited tables (debounced) and redraw
  clearTimeout(tablesTimer);
  tablesTimer = setTimeout(() => {
    O.tables = O.waves.map(mipLevels);
    if (O.node) O.node.port.postMessage({ tables: O.tables });
    drawWave(); drawScope();
  }, 60);
  drawStrip(); drawWave(); drawHarm();
  localStorage.setItem("xdosc.work", JSON.stringify(designJSON()));
}

function wireWaveCanvas() {
  const cv = $("oscWave");
  let last = null;
  const at = (e) => {
    const r = cv.getBoundingClientRect();
    const k = Math.max(0, Math.min(WLEN - 1, Math.round(((e.clientX - r.left) / r.width) * (WLEN - 1))));
    const y = 1 - 2 * ((e.clientY - r.top) / r.height);
    return [k, Math.max(-1, Math.min(1, y * (cv.height / 2) / (cv.height / 2 - 6)))];
  };
  const paint = (e) => {
    const [k, v] = at(e), w = O.waves[O.sel];
    if (last) {
      const [k0, v0] = last, n = Math.abs(k - k0);
      for (let i = 0; i <= n; i++) w[k0 + Math.sign(k - k0) * i] = v0 + (v - v0) * (n ? i / n : 1);
    } else w[k] = v;
    last = [k, v];
    drawWave(); drawStrip();
  };
  cv.addEventListener("pointerdown", (e) => { commit(); cv.setPointerCapture(e.pointerId); last = null; paint(e); });
  cv.addEventListener("pointermove", (e) => { if (cv.hasPointerCapture(e.pointerId)) paint(e); });
  cv.addEventListener("pointerup", () => { last = null; changed(); });
}

function setHarmonic(w, h, mag) {
  let a = 0, b = 0;
  for (let k = 0; k < WLEN; k++) { const j = (h * k) % WLEN; a += w[k] * COS[j]; b += w[k] * SIN[j]; }
  a *= 2 / WLEN; b *= 2 / WLEN;
  const m = Math.hypot(a, b);
  const [na, nb] = m < 1e-6 ? [0, mag] : [a * mag / m, b * mag / m];
  const da = na - a, db = nb - b;
  for (let k = 0; k < WLEN; k++) { const j = (h * k) % WLEN; w[k] += da * COS[j] + db * SIN[j]; }
}

function wireHarmCanvas() {
  const cv = $("oscHarm");
  const edit = (e) => {
    const r = cv.getBoundingClientRect();
    const h = Math.floor(((e.clientX - r.left) / r.width) * 64) + 1;
    if (h < 1 || h > 64) return;
    const yc = (e.clientY - r.top) * cv.height / r.height;
    const frac = (cv.height - 12 - yc) / (cv.height - 14);
    const mag = Math.max(0, Math.min(1, frac)) ** 2;  // inverse of the sqrt display
    setHarmonic(O.waves[O.sel], h, mag < 0.0004 ? 0 : mag);
    drawHarm(); drawWave(); drawStrip();
  };
  cv.addEventListener("pointerdown", (e) => { commit(); cv.setPointerCapture(e.pointerId); edit(e); });
  cv.addEventListener("pointermove", (e) => { if (cv.hasPointerCapture(e.pointerId)) edit(e); });
  cv.addEventListener("pointerup", () => {
    const w = O.waves[O.sel];
    if (w.some((x) => Math.abs(x) > 1)) normalize(w);
    changed();
  });
}

function waveOp(op) {
  const w = O.waves[O.sel], n = O.waves.length, max = O.info.maxWaves, min = O.info.minWaves;
  if (op === "copy") { O.clip = w.slice(); toast("Wave copied"); return; }
  if (op === "paste" && !O.clip) { toast("Copy a wave first", true); return; }
  if (op === "dup" && n >= max) { toast(`At most ${max} waves (memory limit on the synth)`, true); return; }
  if (op === "del" && n <= min) { toast(`At least ${min} waves`, true); return; }
  if ((op === "left" && O.sel === 0) || (op === "right" && O.sel === n - 1)) return;
  commit();
  switch (op) {
    case "normalize": normalize(w); break;
    case "smooth": { const c = w.slice(); for (let k = 0; k < WLEN; k++) w[k] = (c[(k + WLEN - 2) % WLEN] + 2 * c[(k + WLEN - 1) % WLEN] + 3 * c[k] + 2 * c[(k + 1) % WLEN] + c[(k + 2) % WLEN]) / 9; break; }
    case "invert": for (let k = 0; k < WLEN; k++) w[k] = -w[k]; break;
    case "reverse": w.reverse(); break;
    case "odd": { const c = w.slice(); for (let k = 0; k < WLEN; k++) w[k] = (c[k] - c[(k + WLEN / 2) % WLEN]) / 2; normalize(w); break; }
    case "blend": {
      const a = O.waves[Math.max(0, O.sel - 1)], b = O.waves[Math.min(n - 1, O.sel + 1)];
      for (let k = 0; k < WLEN; k++) w[k] = (a[k] + b[k]) / 2;
      break;
    }
    case "paste": O.waves[O.sel] = O.clip.slice(); break;
    case "left": case "right": {
      const j = O.sel + (op === "left" ? -1 : 1);
      [O.waves[O.sel], O.waves[j]] = [O.waves[j], O.waves[O.sel]]; O.sel = j; break;
    }
    case "dup": O.waves.splice(O.sel + 1, 0, w.slice()); O.sel++; break;
    case "del": O.waves.splice(O.sel, 1); O.sel = Math.min(O.sel, O.waves.length - 1); break;
  }
  changed();
}

function loadDesign(d) {
  $("oscName").value = d.name || "";
  O.waves = d.waves.map((w) => Float32Array.from(w));
  O.sel = 0;
  changed();
}

function designJSON() {
  return { name: $("oscName").value.trim(), waves: O.waves.map((w) => Array.from(w, (x) => Math.round(x * 1e5) / 1e5)) };
}

// ---------------------------------------------------------------- audio preview
async function ensureAudio() {
  if (O.ctx) { if (O.ctx.state !== "running") await O.ctx.resume(); return; }
  O.ctx = new AudioContext();
  const url = URL.createObjectURL(new Blob([WORKLET_SRC], { type: "application/javascript" }));
  await O.ctx.audioWorklet.addModule(url);
  O.node = new AudioWorkletNode(O.ctx, "xd-osc", { outputChannelCount: [2] });
  O.node.connect(O.ctx.destination);
  O.node.port.postMessage({ tables: O.tables || O.waves.map(mipLevels), params: O.p });
  $("oscAudio").textContent = "● audio on"; $("oscAudio").className = "status on";
}

async function noteOn(note) {
  if (O.held.has(note)) return;
  O.held.set(note, true);
  keyEl(note, true);
  await ensureAudio();
  O.node.port.postMessage({ on: note });
}
function noteOff(note) {
  if (!O.held.delete(note)) return;
  keyEl(note, false);
  if (O.node) O.node.port.postMessage({ off: note });
}
function allOff() { for (const n of [...O.held.keys()]) noteOff(n); }

const KEYMAP = "awsedftgyhujkolp;'";  // C … F (next octave)
function keyEl(note, down) {
  const el = document.querySelector(`#oscKeys [data-note="${note}"]`);
  if (el) el.classList.toggle("down", down);
}
function buildKeys() {
  const box = $("oscKeys");
  box.innerHTML = "";
  const base = 12 * (O.octave + 1), whites = [0, 2, 4, 5, 7, 9, 11], blacks = { 1: 0, 3: 1, 6: 3, 8: 4, 10: 5 };
  const nW = 15, ww = 100 / nW;
  let wi = 0;
  for (let s = 0; s < 25; s++) {
    const oct = Math.floor(s / 12), pc = s % 12, note = base + s, d = document.createElement("div");
    d.dataset.note = note;
    if (whites.includes(pc)) { d.className = "w"; d.style.left = wi * ww + "%"; d.style.width = ww + "%"; wi++; }
    else { d.className = "b"; d.style.left = ((oct * 7 + blacks[pc]) + 0.68) * ww + "%"; d.style.width = ww * 0.64 + "%"; }
    if (wi > nW) break;
    d.addEventListener("pointerdown", (e) => { d.setPointerCapture(e.pointerId); noteOn(note); });
    d.addEventListener("pointerup", () => noteOff(note));
    d.addEventListener("pointercancel", () => noteOff(note));
    box.appendChild(d);
  }
}

function sendParams() {
  if (O.node) O.node.port.postMessage({ params: O.p });
  markMorph(); drawScope();
}

function buildControls() {
  const box = $("oscCtl");
  const warp = O.info.warpTypes;
  const rows = [
    ["Shape", "shape", 0, 1023, (v) => Math.round(v / 10.23) + "%", 1023, "Shape knob: morph through the waves"],
    ["Shift+Shape", "warp", 0, 1023, (v) => Math.round(v / 10.23) + "%", 1023, "Warp amount"],
    ["Warp Type", "warpType", warp],
    ["Detune", "detune", 0, 100, (v) => v + "%", 100, "Edit menu: adds a second, detuned copy"],
    ["Sub Osc", "sub", 0, 100, (v) => v + "%", 100, "Edit menu: sine one octave down"],
    ["Drive", "drive", 0, 100, (v) => v + "%", 100, "Edit menu: soft saturation"],
    ["LFO → Shape", "lfoInt", -100, 100, (v) => v + "%", 100, "Preview of the synth's LFO with target = Shape"],
    ["LFO rate", "lfoRate", 1, 100, (v) => (0.05 * 1.07 ** v).toFixed(2) + "Hz", null, ""],
    ["Volume", "volume", 0, 100, (v) => v + "%", 100, ""],
  ];
  for (const [label, key, min, max, fmt, scale, title] of rows) {
    const row = document.createElement("div");
    row.className = "prow";
    row.innerHTML = `<label title="${title || ""}">${label}</label>`;
    if (Array.isArray(min)) {
      const sel = document.createElement("select");
      min.forEach((n, i) => sel.add(new Option(`${i + 1} ${n}`, i)));
      sel.onchange = () => { O.p[key] = +sel.value; sendParams(); };
      row.appendChild(sel);
    } else {
      const inp = document.createElement("input"), val = document.createElement("span");
      inp.type = "range"; inp.min = min; inp.max = max; val.className = "val";
      const init = { shape: 0, warp: 0, lfoInt: 0, lfoRate: 34, volume: 50 }[key] ?? 0;
      inp.value = init;
      const upd = () => {
        const v = +inp.value;
        val.textContent = fmt(v);
        O.p[key] = key === "lfoRate" ? 0.05 * 1.07 ** v : v / scale;
        sendParams();
      };
      inp.addEventListener("input", upd);
      upd();
      row.append(inp, val);
    }
    box.appendChild(row);
  }
}

// ---------------------------------------------------------------- saving / building
function fillDesigns(list) {
  const sel = $("oscDesigns");
  sel.length = 1;
  for (const d of list) sel.add(new Option(`${d.name} (${d.waves})${d.built ? " ✓" : ""}`, d.name));
}

async function save() {
  try {
    const r = await api("osc/save", { design: designJSON() });
    fillDesigns(r.designs);
    $("oscName").value = r.name;
    toast(`Saved "${r.name}"`);
  } catch (e) { toast(e.message, true); }
}

async function downloadSource() {
  const r = await fetch("/api/osc/source", { method: "POST", headers: { "Content-Type": "application/json" },
                                              body: JSON.stringify({ design: designJSON() }) });
  if (!r.ok) { toast((await r.json().catch(() => ({}))).detail || r.statusText, true); return; }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = (r.headers.get("Content-Disposition") || "").match(/filename="(.+)"/)?.[1] || "osc_source.zip";
  a.click();
}

function showBuild(b) {
  const log = $("oscLog"), atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 20;
  log.textContent = b.log.join("\n");
  if (atEnd) log.scrollTop = log.scrollHeight;
  $("oscBuild").disabled = b.running;
  $("oscBuild").textContent = b.running ? "⚙ Building…" : "⚙ Build .mnlgxdunit";
  if (b.result) O.lastBuilt = b.result.name;
  $("oscDownload").disabled = !O.lastBuilt;
  const info = $("oscBuildInfo");
  if (!b.docker) info.textContent = "Docker was not found. Install Docker Desktop to compile, or download the C source and build it with the logue SDK.";
  else if (b.running) info.textContent = "Compiling with KORG's logue SDK in Docker…";
  else if (b.error) info.textContent = "Build failed: " + b.error;
  else if (b.result) info.innerHTML = `Built <b>${b.result.file}</b> (${(b.result.payload / 1024).toFixed(1)} KB of 32 KB). ` +
    "Load it into a user oscillator slot with the <b>minilogue xd Sound Librarian</b> (User Oscillators tab), then pick it with MULTI ENGINE → USR.";
  else info.textContent = "Build compiles the design into a .mnlgxdunit. The first build sets up a Docker image (a few minutes, once).";
}

async function pollBuild() {
  if (O.polling) return;
  O.polling = true;
  try {
    for (;;) {
      const b = await api("osc/build");
      showBuild(b);
      if (!b.running) {
        if (b.error) toast("Build failed: " + b.error, true);
        else if (b.result) { toast(`Built ${b.result.file}`); api("osc/info").then((i) => fillDesigns(i.designs)); }
        break;
      }
      await new Promise((r) => setTimeout(r, 700));
    }
  } finally { O.polling = false; }
}

async function build() {
  try { showBuild(await api("osc/build", { design: designJSON() })); pollBuild(); }
  catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------- wiring
async function initOsc() {
  O.info = await api("osc/info");
  fillDesigns(O.info.designs);
  Object.keys(GEN).forEach((g) => $("oscGen").add(new Option(g, g)));
  Object.keys(PRESETS).forEach((p) => $("oscPreset").add(new Option(p, p)));
  buildControls();
  buildKeys();
  wireWaveCanvas();
  wireHarmCanvas();

  let work = null;
  try { work = JSON.parse(localStorage.getItem("xdosc.work") || "null"); } catch { /* ignore */ }
  if (work && Array.isArray(work.waves) && work.waves.length >= 2 && work.waves.every((w) => w.length === WLEN)) loadDesign(work);
  else loadDesign({ name: "MyWaves", waves: PRESETS["Classic: sine → tri → saw → square"]() });

  $("oscGen").onchange = () => {
    const g = $("oscGen").value; if (!g) return;
    commit(); O.waves[O.sel] = GEN[g](); $("oscGen").value = ""; changed();
  };
  $("oscPreset").onchange = () => {
    const p = $("oscPreset").value; if (!p) return;
    commit(); O.waves = PRESETS[p](); O.sel = 0; $("oscPreset").value = ""; changed();
  };
  $("oscDesigns").onchange = async () => {
    const n = $("oscDesigns").value; if (!n) return;
    try { commit(); loadDesign(await api("osc/design/" + encodeURIComponent(n))); O.lastBuilt = null; $("oscDownload").disabled = true; }
    catch (e) { toast(e.message, true); }
    $("oscDesigns").value = "";
  };
  $("oscName").addEventListener("keydown", (e) => e.stopPropagation());
  $("oscName").addEventListener("change", () => localStorage.setItem("xdosc.work", JSON.stringify(designJSON())));
  $("oscSave").onclick = save;
  $("oscDelete").onclick = async () => {
    const n = $("oscName").value.trim();
    if (!n || !confirm(`Delete the saved design "${n}"? (The waves stay in the editor.)`)) return;
    fillDesigns((await api("osc/design/" + encodeURIComponent(n), undefined, "DELETE")).designs);
  };
  $("oscUndo").onclick = undo;
  $("oscRedo").onclick = redo;
  document.querySelectorAll(".oscTools button").forEach((b) => (b.onclick = () => waveOp(b.dataset.op)));
  $("oscBuild").onclick = build;
  $("oscSource").onclick = downloadSource;
  $("oscDownload").onclick = () => { if (O.lastBuilt) window.location = "/api/osc/unit/" + encodeURIComponent(O.lastBuilt); };

  document.addEventListener("keydown", (e) => {
    if ($("oscView").hidden || e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
    const mod = e.metaKey || e.ctrlKey;
    if (mod && e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? redo() : undo(); return; }
    if (mod || e.repeat) return;
    const k = e.key.toLowerCase();
    if (k === "z" || k === "x") { allOff(); O.octave = Math.max(1, Math.min(7, O.octave + (k === "z" ? -1 : 1))); buildKeys(); return; }
    const i = KEYMAP.indexOf(k);
    if (i >= 0) { e.preventDefault(); noteOn(12 * (O.octave + 1) + i); }
  });
  document.addEventListener("keyup", (e) => {
    const i = KEYMAP.indexOf(e.key.toLowerCase());
    if (i >= 0) noteOff(12 * (O.octave + 1) + i);
  });
  window.addEventListener("blur", allOff);
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => { if (b.dataset.tab !== "osc") allOff(); }));

  showBuild(await api("osc/build"));
}

initOsc();
