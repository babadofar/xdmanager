"use strict";

const N = 500;
const $ = (id) => document.getElementById(id);
let S = null;                 // last server state
let selected = new Set();
let anchor = null;            // for shift-range selection
let dropMode = "swap";
let dragSrc = null;           // {indices:[...], block:bool}
const tiles = [];

// ---------------------------------------------------------------- api
async function api(path, body, method) {
  const opts = { method: method || (body === undefined ? "GET" : "POST"), headers: {} };
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch("/api/" + path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || r.statusText);
  return data;
}

async function act(path, body) {
  try {
    const st = await api(path, body);
    if (st && st.slots) apply(st);
    return st;
  } catch (e) { toast(e.message, true); throw e; }
}

function toast(msg, err) {
  const t = $("toast");
  t.textContent = msg; t.className = err ? "err" : ""; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), err ? 6000 : 3000);
}

// ---------------------------------------------------------------- grid
function buildGrid() {
  const grid = $("grid");
  for (let b = 0; b < N / 100; b++) {
    const bank = document.createElement("div");
    bank.className = "bank";
    bank.innerHTML = `<h2>Programs ${b * 100 + 1}–${b * 100 + 100}</h2>`;
    const wrap = document.createElement("div");
    wrap.className = "tiles";
    for (let k = 0; k < 100; k++) {
      const i = b * 100 + k;
      const t = document.createElement("div");
      t.className = "tile";
      t.draggable = true;
      t.dataset.i = i;
      t.innerHTML = `<div class="n">${i + 1}</div><div class="nm"></div>`;
      t.addEventListener("click", (e) => onClick(i, e));
      t.addEventListener("dblclick", () => startRename(i));
      t.addEventListener("dragstart", (e) => onDragStart(i, e));
      t.addEventListener("dragend", onDragEnd);
      t.addEventListener("dragover", (e) => { e.preventDefault(); t.classList.add("dragover"); });
      t.addEventListener("dragleave", () => t.classList.remove("dragover"));
      t.addEventListener("drop", (e) => onDrop(i, e));
      wrap.appendChild(t);
      tiles.push(t);
    }
    bank.appendChild(wrap);
    grid.appendChild(bank);
  }
}

function apply(st) {
  S = st;
  const q = $("filter").value.trim().toLowerCase();
  st.slots.forEach((s, i) => {
    const t = tiles[i];
    t.querySelector(".nm").textContent = s ? s.name : "—";
    t.classList.toggle("unknown", !s);
    t.classList.toggle("changed", !!(s && s.changed));
    t.classList.toggle("selected", selected.has(i));
    t.classList.toggle("filtered", !!q && !(s && s.name.toLowerCase().includes(q)));
    t.title = s ? `${i + 1}: ${s.name}${s.changed ? " (changed)" : ""}${s.onDevice ? "" : " (not read from synth)"}` : `${i + 1}: unknown – pull from synth`;
  });
  $("btnUndo").disabled = !st.canUndo;
  $("btnRedo").disabled = !st.canRedo;
  $("btnPush").textContent = `Push ${st.changedCount ? "(" + st.changedCount + ")" : ""}`;
  $("btnPush").disabled = !st.changedCount || !st.connected;
  $("btnPull").disabled = !st.connected;
  const c = st.connected, cs = $("connStatus");
  cs.textContent = c ? (c.demo ? "demo synth" : "connected") : "offline";
  cs.className = "status " + (c ? (c.demo ? "demo" : "on") : "off");
  cs.title = c ? `in: ${c.input}\nout: ${c.output}\nch: ${c.channel + 1}` : "";
  renderPanel();
  if (st.job && st.job.running) pollJob();
}

// ---------------------------------------------------------------- selection
function onClick(i, e) {
  if (e.metaKey || e.ctrlKey) {
    selected.has(i) ? selected.delete(i) : selected.add(i);
    anchor = i;
  } else if (e.shiftKey && anchor !== null) {
    const [a, b] = [Math.min(anchor, i), Math.max(anchor, i)];
    selected = new Set();
    for (let k = a; k <= b; k++) selected.add(k);
  } else {
    selected = new Set([i]);
    anchor = i;
  }
  apply(S);
}

function single() { return selected.size === 1 ? [...selected][0] : null; }

function renderPanel() {
  const i = single();
  const s = i !== null ? S.slots[i] : null;
  $("noSel").hidden = i !== null;
  $("sel").hidden = i === null;
  if (i === null) return;
  $("selNum").textContent = i + 1;
  if (document.activeElement !== $("selName")) $("selName").value = s ? s.name : "";
  $("selName").disabled = !s;
  $("selFlags").textContent = !s ? "Unknown – pull from the synth" :
    [s.changed ? "● changed (not yet on synth)" : "✓ same as synth",
     s.onDevice ? "" : "slot not read from synth"].filter(Boolean).join(" · ");
  $("btnAudition").disabled = !s || !S.connected;
  $("btnRevert").disabled = !s || !s.changed;
  $("btnExport").disabled = !s;
  $("btnExportProg").disabled = !s;
  $("btnEdit").disabled = !s;
}

// ---------------------------------------------------------------- drag & drop
function onDragStart(i, e) {
  if (selected.size > 1 && selected.has(i)) dragSrc = { indices: [...selected].sort((a, b) => a - b), block: true };
  else dragSrc = { indices: [i], block: false };
  dragSrc.indices.forEach((k) => tiles[k].classList.add("dragging"));
  e.dataTransfer.effectAllowed = "copyMove";
  e.dataTransfer.setData("text/plain", String(i));
}

function onDragEnd() {
  tiles.forEach((t) => t.classList.remove("dragging", "dragover"));
}

async function onDrop(dst, e) {
  e.preventDefault();
  onDragEnd();
  if (!dragSrc) return;
  const { indices, block } = dragSrc;
  dragSrc = null;
  if (block) {
    const n = indices.length;
    const d = Math.min(dst, N - n);
    await act("move_block", { indices, dst: d });
    selected = new Set(Array.from({ length: n }, (_, k) => d + k));
  } else {
    const src = indices[0];
    if (src === dst) return;
    const mode = e.altKey ? "move" : e.shiftKey ? "copy" : dropMode;
    await act(mode, { src, dst });
    selected = new Set([dst]);
    anchor = dst;
  }
  apply(S);
}

// ---------------------------------------------------------------- rename
function startRename(i) {
  const s = S.slots[i];
  if (!s) return;
  const nm = tiles[i].querySelector(".nm");
  const inp = document.createElement("input");
  inp.maxLength = 12;
  inp.value = s.name;
  nm.replaceWith(inp);
  inp.focus(); inp.select();
  let done = false;
  const finish = async (save) => {
    if (done) return; done = true;
    inp.replaceWith(nm);
    if (save && inp.value !== s.name) await act("rename", { slot: i, name: inp.value });
  };
  inp.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") finish(true);
    if (e.key === "Escape") finish(false);
  });
  inp.addEventListener("blur", () => finish(true));
}

// ---------------------------------------------------------------- jobs
let polling = false;
async function pollJob() {
  if (polling) return;
  polling = true;
  $("progress").hidden = false;
  try {
    for (;;) {
      const j = await api("job");
      $("bar").style.width = j.total ? (100 * j.done / j.total) + "%" : "0";
      $("progText").textContent = `${j.name}: ${j.done} / ${j.total}`;
      if (!j.running) {
        if (j.error) toast(j.error, true); else if (j.message) toast(j.message);
        break;
      }
      await new Promise((r) => setTimeout(r, 300));
    }
  } finally {
    polling = false;
    $("progress").hidden = true;
    apply(await api("state"));
  }
}

// ---------------------------------------------------------------- toolbar
async function loadPorts() {
  const p = await api("ports");
  const fill = (sel, names, pref) => {
    sel.innerHTML = "";
    if (!names.length) sel.innerHTML = "<option value=''>(no ports)</option>";
    names.forEach((n) => sel.add(new Option(n, n)));
    const hit = names.find((n) => n.toLowerCase().includes("minilogue xd") && pref.some((k) => n.toLowerCase().includes(k)))
      || names.find((n) => n.toLowerCase().includes("minilogue xd"));
    if (hit) sel.value = hit;
  };
  fill($("inPort"), p.inputs, ["kbd", "knob"]);
  fill($("outPort"), p.outputs, ["sound"]);
}

function wire() {
  for (let c = 0; c < 16; c++) $("channel").add(new Option("Ch " + (c + 1), c));
  $("inPort").addEventListener("focus", loadPorts);
  $("btnConnect").onclick = () => act("connect", {
    input: $("inPort").value || null, output: $("outPort").value || null,
    channel: +$("channel").value,
  }).then(() => toast("Connected"));
  $("btnDemo").onclick = () => act("connect", { demo: true }).then(() => toast("Using simulated synth"));
  $("btnPull").onclick = async () => {
    if (S.changedCount && !confirm(`Pulling will replace your ${S.changedCount} unpushed change(s) with what's on the synth. Continue?`)) return;
    await api("pull", { adopt: true }); pollJob();
  };
  $("btnPush").onclick = async () => {
    const changed = S.slots.map((s, i) => (s && s.changed ? i + 1 : null)).filter(Boolean);
    if (!confirm(`Write ${changed.length} program(s) to the synth?\n\nSlots: ${changed.slice(0, 40).join(", ")}${changed.length > 40 ? " …" : ""}\n\nA backup of the current synth contents is saved first.`)) return;
    try { await api("push", {}); pollJob(); } catch (e) { toast(e.message, true); }
  };
  $("btnUndo").onclick = () => act("undo", {});
  $("btnRedo").onclick = () => act("redo", {});
  document.querySelectorAll("#dropMode button").forEach((b) => b.onclick = () => {
    dropMode = b.dataset.mode;
    document.querySelectorAll("#dropMode button").forEach((x) => x.classList.toggle("on", x === b));
  });
  $("filter").addEventListener("input", () => apply(S));

  $("selName").addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") $("selName").blur();
  });
  $("selName").addEventListener("change", () => {
    const i = single();
    if (i !== null && S.slots[i] && $("selName").value !== S.slots[i].name) act("rename", { slot: i, name: $("selName").value });
  });
  $("btnAudition").onclick = () => api("audition", { slot: single() }).catch((e) => toast(e.message, true));
  $("btnRevert").onclick = () => act("revert", { slot: single() });
  $("btnExport").onclick = () => { window.location = "/api/export/" + single(); };
  $("btnExportProg").onclick = () => { window.location = "/api/export/" + single() + "?fmt=prog"; };
  $("btnExportLib").onclick = async () => {
    const missing = S.slots.filter((s) => !s).length;
    if (missing) { toast(`${missing} slots are unknown – pull all first`, true); return; }
    window.location = "/api/export_library";
  };
  $("importFile").addEventListener("change", async (e) => {
    const f = e.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("file", f);
    const i = single();
    e.target.value = "";
    const r = await act("import/" + i, fd);
    selected = new Set(Array.from({ length: r.imported }, (_, k) => i + k)); apply(S);
    toast(`Imported ${r.imported} program(s) from ${f.name} into slot ${i + 1}${r.imported > 1 ? "–" + (i + r.imported) : ""}`);
  });
  $("btnMoveTo").onclick = async () => {
    const i = single(), d = +$("moveTarget").value - 1;
    if (i === null || !(d >= 0 && d < N)) return;
    await act(dropMode === "copy" ? "copy" : dropMode, { src: i, dst: d });
    selected = new Set([d]); anchor = d; apply(S);
    tiles[d].scrollIntoView({ block: "center" });
  };

  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
    if (!$("oscView").hidden) return;  // the oscillator tab uses the keyboard to play notes
    const mod = e.metaKey || e.ctrlKey;
    if (mod && e.key.toLowerCase() === "z") { e.preventDefault(); act(e.shiftKey ? "redo" : "undo", {}); return; }
    const i = single();
    if (e.key === " " && i !== null) { e.preventDefault(); $("btnAudition").click(); return; }
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -10, ArrowDown: 10 }[e.key];
    if (step && i !== null) {
      e.preventDefault();
      const j = Math.max(0, Math.min(N - 1, i + step));
      if (e.altKey) { act("swap", { src: i, dst: j }).then(() => { selected = new Set([j]); anchor = j; apply(S); }); }
      else { selected = new Set([j]); anchor = j; apply(S); }
      tiles[j].scrollIntoView({ block: "nearest" });
    }
    if (e.key === "Enter" && i !== null) { e.preventDefault(); startRename(i); }
  });
}

buildGrid();
wire();
loadPorts();
api("state").then(apply);
