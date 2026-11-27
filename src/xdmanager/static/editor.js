"use strict";
// Patch editor. Relies on globals from app.js: api, act, toast, S, single, apply.

const ED = { schema: null, values: {}, rows: {}, pending: {}, inflight: false, timer: null, lastErr: null };

// ---------------------------------------------------------------- value display
function fmtCent(v) {
  const seg = [[0, 4, -1200, -1200], [4, 356, -1200, -256], [356, 476, -256, -16], [476, 492, -16, 0],
               [492, 532, 0, 0], [532, 548, 0, 16], [548, 668, 16, 256], [668, 1020, 256, 1200], [1020, 1023, 1200, 1200]];
  for (const [a, b, ca, cb] of seg) if (v <= b) return Math.round(ca + (cb - ca) * (v - a) / Math.max(1, b - a));
  return 1200;
}
function fmtEgInt(v) {
  if (v < 11) return -100;
  if (v < 492) return -((492 - v) ** 2 * 4641 * 100) / 0x40000000;
  if (v <= 532) return 0;
  if (v <= 1013) return ((v - 532) ** 2 * 4641 * 100) / 0x40000000;
  return 100;
}
function display(p, v) {
  const sign = (x) => (x > 0 ? "+" : "") + x;
  switch (p.fmt) {
    case "cent": return sign(fmtCent(v)) + "c";
    case "egint": return sign(Math.round(fmtEgInt(v))) + "%";
    case "bipolar": return sign(v - 100) + "%";
    case "db": return sign(((v - 102) * 0.2).toFixed(1)) + "dB";
    case "semi13": return sign(v - 13);
    case "semi12": return sign(v - 12);
    case "cent50": return sign(v - 50) + "c";
    default: return String(v);
  }
}

// Which params are irrelevant given the current settings (dimmed, still editable).
function irrelevant(key, v) {
  const mt = v.multi_type, ft = v.modfx_type;
  const rules = {
    multi_noise: mt !== 0, shape_noise: mt !== 0, shift_shape_noise: mt !== 0,
    multi_vpm: mt !== 1, shape_vpm: mt !== 1, shift_shape_vpm: mt !== 1,
    vpm_feedback: mt !== 1, vpm_noise: mt !== 1, vpm_shape_mod: mt !== 1,
    vpm_mod_attack: mt !== 1, vpm_mod_decay: mt !== 1, vpm_mod_keytrack: mt !== 1,
    multi_user: mt !== 2, shape_user: mt !== 2, shift_shape_user: mt !== 2,
    modfx_chorus: ft !== 1, modfx_ensemble: ft !== 2, modfx_phaser: ft !== 3,
    modfx_flanger: ft !== 4, modfx_user: ft !== 5,
    arp_gate: v.voice_mode_type !== 1, arp_rate: v.voice_mode_type !== 1,
  };
  if (/^modfx_(type|chorus|ensemble|phaser|flanger|user|time|depth)$/.test(key) && !v.modfx_on) return true;
  if (/^delay_(?!on)/.test(key) && !v.delay_on) return true;
  if (/^reverb_(?!on)/.test(key) && !v.reverb_on) return true;
  return !!rules[key];
}

// ---------------------------------------------------------------- build UI
function buildEditor() {
  const root = $("edGroups");
  root.innerHTML = "";
  for (const g of ED.schema.groups) {
    const box = document.createElement("div");
    box.className = "pgroup";
    box.innerHTML = `<h3>${g}</h3>`;
    for (const p of ED.schema.params.filter((x) => x.group === g)) {
      const row = document.createElement("div");
      row.className = "prow";
      const lab = document.createElement("label");
      lab.textContent = p.label;
      lab.title = p.key;
      row.appendChild(lab);
      let input, val = null;
      if (p.options) {
        input = document.createElement("select");
        p.options.forEach(([k, name]) => input.add(new Option(name, k)));
        input.addEventListener("change", () => { checkpoint(); queueSet(p.key, +input.value); });
      } else {
        input = document.createElement("input");
        input.type = "range"; input.min = p.min; input.max = p.max;
        val = document.createElement("span");
        val.className = "val";
        input.addEventListener("pointerdown", checkpoint);
        input.addEventListener("input", () => { val.textContent = display(p, +input.value); queueSet(p.key, +input.value); });
        input.addEventListener("dblclick", () => {  // double-click: type an exact value
          const s = prompt(`${p.label} (${p.min}–${p.max})`, input.value);
          if (s !== null && s.trim() !== "" && !isNaN(+s)) { checkpoint(); queueSet(p.key, +s); }
        });
      }
      row.appendChild(input);
      if (val) row.appendChild(val);
      box.appendChild(row);
      ED.rows[p.key] = { p, row, input, val };
    }
    root.appendChild(box);
  }
}

function renderEditor(st) {
  ED.values = st.values;
  if (document.activeElement !== $("edName")) $("edName").value = st.name;
  $("edSource").textContent = "from " + st.source;
  $("edBack").disabled = !st.canBack;
  for (const [k, r] of Object.entries(ED.rows)) {
    const v = st.values[k];
    if (document.activeElement !== r.input || r.p.options) {
      r.input.value = v;
      if (r.p.options && ![...r.input.options].some((o) => +o.value === v)) r.input.add(new Option(`(${v})`, v));
    }
    if (r.val) r.val.textContent = display(r.p, v);
    r.row.classList.toggle("dim", irrelevant(k, st.values));
  }
  const live = S && S.connected;
  $("edLive").textContent = live ? "● live on synth" : "not live";
  $("edLive").className = "status " + (live ? "on" : "off");
  if (st.auditionError && st.auditionError !== ED.lastErr) toast("Synth: " + st.auditionError, true);
  ED.lastErr = st.auditionError;
}

// ---------------------------------------------------------------- talking to the server
function queueSet(key, v) {
  ED.pending[key] = v;
  ED.values[key] = v;
  if (ED.rows[key]) ED.rows[key].row.classList.toggle("dim", irrelevant(key, ED.values));
  if (!ED.timer) ED.timer = setTimeout(flush, 40);
}

async function flush() {
  ED.timer = null;
  if (ED.inflight || !Object.keys(ED.pending).length) return;
  const values = ED.pending;
  ED.pending = {};
  ED.inflight = true;
  try { renderEditor(await api("editor/set", { values })); }
  catch (e) { toast(e.message, true); }
  finally {
    ED.inflight = false;
    if (Object.keys(ED.pending).length) flush();
  }
}

function checkpoint() { api("editor/checkpoint", {}).then((st) => ($("edBack").disabled = !st.canBack)); }

async function edCall(path, body) {
  try { renderEditor(await api(path, body || {})); }
  catch (e) { toast(e.message, true); }
}

function defaultSaveSlot() {
  if (!S) return 1;
  const i = single();
  if (i !== null) return i + 1;
  const init = S.slots.findIndex((s) => s && s.name === "Init Program");
  return init >= 0 ? init + 1 : 1;
}

function showTab(tab) {
  $("libraryView").hidden = tab !== "library";
  $("editorView").hidden = tab !== "editor";
  $("oscView").hidden = tab !== "osc";
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
  if (tab === "editor") {
    if (!$("edSaveSlot").value) $("edSaveSlot").value = defaultSaveSlot();
    api("editor").then(renderEditor);
  } else if (tab === "library" && S) {
    api("state").then(apply);
  }
}

// ---------------------------------------------------------------- wiring
async function initEditor() {
  ED.schema = await api("params");
  buildEditor();
  ED.schema.templates.forEach((t) => $("edTemplate").add(new Option(t, t)));

  document.querySelectorAll("#tabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));

  $("btnEdit").onclick = async () => {
    const i = single();
    if (i === null) return;
    await edCall("editor/load", { slot: i });
    $("edSaveSlot").value = i + 1;
    showTab("editor");
  };
  $("edTemplate").onchange = async () => {
    const t = $("edTemplate").value;
    if (!t) return;
    await edCall("editor/load", { template: t });
    $("edTemplate").value = "";
  };
  $("edFromSynth").onclick = () => edCall("editor/load", { from_synth: true });
  $("edRandom").onclick = () => edCall("editor/randomize", { fx: false });
  $("edRandomFx").onclick = () => edCall("editor/randomize", { fx: true });
  $("edAmount").oninput = () => ($("edAmountVal").textContent = $("edAmount").value + "%");
  $("edMutate").onclick = () => edCall("editor/mutate", { amount: $("edAmount").value / 100 });
  $("edBack").onclick = () => edCall("editor/back");
  $("edMorph").addEventListener("pointerdown", () => {
    if (!$("edMorphSlot").value) toast("Enter a slot number to morph towards first", true);
    else checkpoint();
  });
  let morphBusy = false;
  $("edMorph").oninput = async () => {
    const slot = +$("edMorphSlot").value - 1;
    if (slot < 0 || morphBusy) return;
    morphBusy = true;
    await edCall("editor/morph", { slot, t: $("edMorph").value / 100 });
    morphBusy = false;
  };
  $("edName").addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") $("edName").blur(); });
  $("edName").addEventListener("change", () => edCall("editor/set", { name: $("edName").value }));
  $("edSave").onclick = async () => {
    const slot = +$("edSaveSlot").value - 1;
    if (!(slot >= 0 && slot < 500)) { toast("Choose a slot 1–500", true); return; }
    const cur = S && S.slots[slot];
    if (cur && cur.name !== "Init Program" &&
        !confirm(`Replace "${cur.name}" in slot ${slot + 1}?\n\n(This changes your working copy; press Push to write it to the synth. Undo works in the Library tab.)`)) return;
    try {
      apply(await api("editor/save", { slot }));
      toast(`Saved "${$("edName").value}" to slot ${slot + 1} – press Push to send it to the synth`);
    } catch (e) { toast(e.message, true); }
  };
}

initEditor();
