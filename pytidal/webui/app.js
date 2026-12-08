/* pytidal browser front end: editor with completion and lint, piano roll, player. No libraries. */
(() => {
"use strict";
const TOKEN = window.PYTIDAL_TOKEN;
const $ = (id) => document.getElementById(id);
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const PALETTE = ["#50a0ff", "#ff8c3c", "#5ac878", "#e65a8c", "#b482ff", "#f0d246", "#46c8d2", "#c86e5a", "#96c846", "#7878f0", "#f0a0be", "#8c8c8c"];

async function api(path, body) {
  const opts = { headers: { "X-Pytidal-Token": TOKEN } };
  if (body !== undefined) { opts.method = "POST"; opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, opts);
  let data = null;
  try { data = await r.json(); } catch (e) { /* not json */ }
  if (!r.ok) throw new Error((data && data.error && data.error.message) || ("HTTP " + r.status));
  return data;
}

/* ------------------------------------------------------------------------------------------------------------ state */
const S = {
  st: null,            // the latest state from the server
  recv: 0,             // performance.now() when it arrived
  symbols: null,
  byName: {},          // name -> symbol (methods win over top-level for dotted lookups: see lookup())
  diags: [],           // lint + run problems
  runError: null,
  dirty: false,
  roll: { left: 0, cycles: 8, follow: true, data: null, from: 0, to: 0, version: -1, fetching: false, lastFetch: 0 },
  audio: null,
  runTexts: {},        // run id -> the editor text when that code was run (positions of playing notes refer to it)
  activeRaw: [],       // what the server says is sounding: [run, line, column, end column]
  playRanges: [],      // the same, as [start, end] offsets in the text as it is now
  playSection: null,   // the name of the section that is playing
  playSig: "",
  selRanges: [],       // the characters of the code behind the note selected on the roll, in the text as it is now
  armed: null,         // the track that a double-click on the roll adds notes to
};

/* ------------------------------------------------------------------------------------------------------- symbols */
const KEYWORDS = new Set("and as assert break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield True False None".split(" "));
const PY_BUILTINS = ["print", "range", "len", "list", "dict", "tuple", "set", "int", "float", "str", "min", "max", "sum", "abs", "round", "enumerate", "zip", "map", "sorted", "reversed", "open", "lambda"];
let topNames = new Set(), methodNames = new Set(), miniFuncs = new Set();

function indexSymbols(sym) {
  S.symbols = sym;
  topNames = new Set(sym.top.map((t) => t.name));
  methodNames = new Set(sym.methods.map((m) => m.name));
  miniFuncs = new Set(sym.controls.concat(["s", "n", "note", "struct", "mask", "fast", "slow", "early", "late", "segment", "ply", "iter", "degrade_by", "euclid", "arp"]));
  scheduleHighlight();
}
function lookup(name, dotted) {
  const sym = S.symbols; if (!sym) return null;
  const m = sym.methods.find((x) => x.name === name), t = sym.top.find((x) => x.name === name);
  return dotted ? (m || t || null) : (t || m || null);
}

/* ---------------------------------------------------------------------------------------------------- tokenizer */
function tokenize(code) {
  const n = code.length, tc = new Uint8Array(n);
  const paint = (a, b, c) => { for (let i = a; i < b; i++) tc[i] = c; };
  let i = 0;
  while (i < n) {
    const ch = code[i];
    if (ch === "#") { let j = code.indexOf("\n", i); if (j < 0) j = n; paint(i, j, 1); i = j; continue; }
    if (/[A-Za-z_]/.test(ch)) {
      let j = i; while (j < n && /[\w]/.test(code[j])) j++;
      const word = code.slice(i, j);
      // a string prefix (r"..", f"..", b"..") belongs to the string
      if (/^[rRbBfFuU]{1,2}$/.test(word) && (code[j] === '"' || code[j] === "'")) { i = scanString(code, tc, i, j); continue; }
      let c = 0;
      const prev = code[i - 1];
      let k = j; while (k < n && (code[k] === " " || code[k] === "\t")) k++;
      if (KEYWORDS.has(word)) c = 4;
      else if (prev === ".") c = (code[k] === "(") ? 6 : 0;
      else if (code[k] === "(") c = 5;
      else if (topNames.has(word) && S.symbols && S.symbols.top.find((t) => t.name === word && t.kind === "pattern")) c = 7;
      paint(i, j, c); i = j; continue;
    }
    if (/[0-9]/.test(ch) || (ch === "." && /[0-9]/.test(code[i + 1] || ""))) {
      let j = i; while (j < n && /[0-9._eE]/.test(code[j])) j++;
      paint(i, j, 3); i = j; continue;
    }
    if (ch === '"' || ch === "'") { i = scanString(code, tc, i, i); continue; }
    i++;
  }
  return tc;
}
function scanString(code, tc, start, quotePos) {
  const n = code.length, q = code[quotePos];
  const triple = code.startsWith(q + q + q, quotePos);
  let j = quotePos + (triple ? 3 : 1);
  const contentStart = j;
  while (j < n) {
    if (code[j] === "\\") { j += 2; continue; }
    if (triple ? code.startsWith(q + q + q, j) : code[j] === q) break;
    if (!triple && code[j] === "\n") break;
    j++;
  }
  const contentEnd = Math.min(j, n);
  const end = Math.min(j + (triple ? 3 : 1), n);
  for (let k = start; k < end; k++) tc[k] = 2;
  // mini-notation colouring inside strings that are arguments of pattern functions
  if (!triple && !/[fF]/.test(code.slice(start, quotePos))) {
    const before = code.slice(Math.max(0, start - 60), start);
    const m = /([A-Za-z_]\w*)\s*\(\s*(?:[^()]*,\s*)?$/.exec(before);
    if (m && miniFuncs.has(m[1])) {
      for (let k = contentStart; k < contentEnd; k++) {
        const c = code[k];
        if ("[]<>{}(),*/!@?~%|.:_".includes(c)) tc[k] = 8;
        else if (/[0-9]/.test(c)) tc[k] = 9;
        else tc[k] = 10;
      }
      for (let k = contentStart; k < contentEnd; k++) { if (/[0-9]/.test(code[k]) && k > contentStart && /[A-Za-z_]/.test(code[k - 1])) tc[k] = 10; }
    }
  }
  return end;
}

/* ----------------------------------------------------------------------------------------------------- the editor */
const ta = $("code"), hl = $("hl"), gutter = $("gutter"), acBox = $("ac");
let lintTimer = null, hlTimer = null;

function lineStarts(text) { const out = [0]; for (let i = 0; i < text.length; i++) if (text[i] === "\n") out.push(i + 1); return out; }
function offsetOf(starts, text, line, col) { const s = starts[Math.min(Math.max(line - 1, 0), starts.length - 1)]; return Math.min(s + col, text.length); }

function scheduleHighlight() { if (hlTimer) return; hlTimer = requestAnimationFrame(() => { hlTimer = null; renderHighlight(); }); }

function renderHighlight() {
  const code = ta.value, n = code.length, tc = tokenize(code);
  const dm = new Uint8Array(n);
  const pm = new Uint8Array(n);                 // 1: a note that is sounding now; 2: the name of the section that is playing
  for (const [a, b] of S.playRanges) for (let k = Math.max(a, 0); k < Math.min(b, n); k++) pm[k] = 1;
  for (const [a, b] of S.selRanges) for (let k = Math.max(a, 0); k < Math.min(b, n); k++) pm[k] = 3;
  if (S.playSection) {
    const re = new RegExp("([\"'])" + S.playSection.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\1", "g");
    let m; while ((m = re.exec(code)) !== null) for (let k = m.index; k < m.index + m[0].length; k++) if (!pm[k]) pm[k] = 2;
  }
  const starts = lineStarts(code);
  const all = S.diags.concat(S.runError ? [S.runError] : []);
  const sevRank = { info: 1, warning: 2, error: 3 };
  for (const d of all) {
    const a = offsetOf(starts, code, d.line, d.col);
    let b = offsetOf(starts, code, d.end_line || d.line, d.end_col != null ? d.end_col : d.col + 1);
    if (b <= a) b = Math.min(a + 1, n);
    const r = sevRank[d.severity] || 1;
    for (let k = a; k < b; k++) if (dm[k] < r) dm[k] = r;
  }
  let html = "", i = 0;
  while (i < n) {
    let j = i + 1;
    while (j < n && tc[j] === tc[i] && dm[j] === dm[i] && pm[j] === pm[i]) j++;
    const cls = (tc[i] ? "t" + tc[i] : "") + (dm[i] ? " d" + dm[i] : "") + (pm[i] ? " p" + pm[i] : "");
    const text = esc(code.slice(i, j));
    html += cls ? `<span class="${cls.trim()}">${text}</span>` : text;
    i = j;
  }
  hl.innerHTML = html + "\n ";
  renderGutter(code, all);
  syncScroll();
}

function renderGutter(code, all) {
  const count = code.split("\n").length;
  const worst = {}, text = {};
  const rank = { info: 1, warning: 2, error: 3 };
  for (const d of all) {
    for (let l = d.line; l <= (d.end_line || d.line); l++) {
      if (!worst[l] || rank[d.severity] > rank[worst[l]]) worst[l] = d.severity;
      text[l] = (text[l] ? text[l] + "\n" : "") + d.message;
    }
  }
  let html = "";
  for (let l = 1; l <= count; l++) {
    const sev = worst[l];
    const mark = sev ? (sev === "error" ? "●" : sev === "warning" ? "▲" : "○") : "";
    html += `<div class="ln ${sev || ""}" data-l="${l}" ${sev ? `title="${esc(text[l]).replace(/"/g, "&quot;")}"` : ""}><span class="mark">${mark}</span>${l}</div>`;
  }
  gutter.innerHTML = html;
  gutter.scrollTop = ta.scrollTop;
}

function syncScroll() { hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft; gutter.scrollTop = ta.scrollTop; }
ta.addEventListener("scroll", () => { syncScroll(); if (ac.open) renderAc(); });

function onEdit() {
  S.dirty = true; $("filename").classList.add("dirty");
  S.runError = null;
  updatePlaying(true);
  scheduleHighlight();
  clearTimeout(lintTimer); lintTimer = setTimeout(runLint, 350);
}
async function runLint() {
  try {
    const r = await api("/api/lint", { code: ta.value });
    S.diags = r.diagnostics; renderProblems(); scheduleHighlight(); updateStatus();
  } catch (e) { /* server busy or gone */ }
}

/* caret helpers */
function caret() { return ta.selectionStart; }
function lineCol(pos) { const before = ta.value.slice(0, pos); const l = before.split("\n"); return { line: l.length, col: l[l.length - 1].length }; }
function insertText(text, start, end) {
  ta.focus();
  if (start != null) ta.setSelectionRange(start, end != null ? end : start);
  // execCommand keeps the browser's undo history working
  if (!document.execCommand || !document.execCommand("insertText", false, text)) {
    ta.setRangeText(text, ta.selectionStart, ta.selectionEnd, "end");
  }
  onEdit();
}

/* ---- analysing the text before the caret: inside a string? which call are we in? which argument? */
function analyze(text, pos) {
  const stack = [];                 // open brackets: {ch, name, method, commas, at, kw}
  let i = 0, inStr = null;
  const prefix = text.slice(0, pos);
  const n = prefix.length;
  let lastIdent = null, lastIdentMethod = false, lastIdentEnd = -1;
  while (i < n) {
    const ch = prefix[i];
    if (ch === "#") { while (i < n && prefix[i] !== "\n") i++; continue; }
    if (ch === '"' || ch === "'") {
      const triple = prefix.startsWith(ch + ch + ch, i);
      const q = triple ? ch + ch + ch : ch;
      let j = i + q.length;
      let closed = false;
      while (j < n) {
        if (prefix[j] === "\\") { j += 2; continue; }
        if (prefix.startsWith(q, j)) { closed = true; j += q.length; break; }
        if (!triple && prefix[j] === "\n") break;
        j++;
      }
      if (!closed && j >= n) { inStr = { start: i + q.length, quote: ch, triple }; break; }
      i = closed ? j : j + 1; continue;
    }
    if (/[A-Za-z_]/.test(ch)) {
      let j = i; while (j < n && /\w/.test(prefix[j])) j++;
      lastIdent = prefix.slice(i, j); lastIdentMethod = prefix[i - 1] === "."; lastIdentEnd = j; i = j; continue;
    }
    if ("([{".includes(ch)) {
      const named = ch === "(" && lastIdentEnd >= 0 && /^\s*$/.test(prefix.slice(lastIdentEnd, i));
      stack.push({ ch, name: named ? lastIdent : null, method: named ? lastIdentMethod : false, commas: 0, at: i, kwargs: [] });
    } else if (")]}".includes(ch)) { stack.pop(); }
    else if (ch === "," && stack.length) { stack[stack.length - 1].commas++; }
    if (!/\s/.test(ch)) { if (!/[A-Za-z_\w]/.test(ch)) lastIdentEnd = -1; }
    i++;
  }
  const call = [...stack].reverse().find((s) => s.ch === "(" && s.name);
  return { inStr, stack, call };
}

/* ---- completion ---- */
let ac = { items: [], sel: 0, from: 0, open: false };
let suppressAc = false;
const NOTE_NAMES = (() => { const out = []; for (let o = 1; o <= 6; o++) for (const n of ["c", "c#", "d", "eb", "e", "f", "f#", "g", "ab", "a", "bb", "b"]) out.push(n + o); return out; })();

function fuzzy(items, query, key) {
  const q = query.toLowerCase();
  if (!q) return items.slice();
  const scored = [];
  for (const it of items) {
    const name = key(it).toLowerCase();
    let score = -1;
    if (name.startsWith(q)) score = 0 + name.length / 1000;
    else if (name.includes(q)) score = 1 + name.indexOf(q) / 100;
    else { let k = 0; for (const c of name) if (c === q[k]) k++; if (k === q.length) score = 2 + name.length / 1000; }
    if (score >= 0) scored.push([score, it]);
  }
  scored.sort((a, b) => a[0] - b[0]);
  return scored.map((s) => s[1]);
}

function completions(force) {
  const text = ta.value, pos = caret();
  const info = analyze(text, pos);
  const sym = S.symbols; if (!sym) return null;
  if (info.inStr) {
    const lineStart = text.lastIndexOf("\n", pos - 1) + 1;
    const inner = text.slice(info.inStr.start, pos);
    const word = /[\w#&]*$/.exec(inner)[0];
    const from = pos - word.length;
    const before = text.slice(Math.max(0, info.inStr.start - 40), info.inStr.start - 1);
    const kw = /(\w+)\s*=\s*$/.exec(before);
    const fname = info.call ? info.call.name : null;
    let list = null;
    if (kw && kw[1] === "curve") list = sym.curves;
    else if (fname === "s" || fname === "sound") list = sym.sounds;
    else if (fname === "note") list = NOTE_NAMES;
    else if (fname === "scale") {
      const root = /^([A-Ga-g][#b]?):([\w]*)$/.exec(inner.split(/[\s]/).pop());
      list = root ? sym.scales : ["C", "D", "E", "F", "G", "A", "B", "Bb", "Eb", "Ab", "C#", "F#"].map((r) => r + ":");
    } else if (fname === "arp") list = sym.arp;
    else if (fname === "vowel") list = sym.vowels;
    else if (fname === "kit") list = sym.kits;
    else if (fname === "samples" || fname === "load_midi" || fname === "soundfont") return null;
    if (!list) return null;
    if (!force && !word && !/[ \[<(,]/.test(inner.slice(-1)) && inner.length) return null;
    const items = fuzzy(list.map((x) => ({ name: x, kind: "value", sig: "", doc: "" })), word, (x) => x.name);
    if (!items.length) return null;
    return { items: items.slice(0, 60), from, to: pos, plain: true };
  }
  const prefix = /[A-Za-z_]\w*$/.exec(text.slice(0, pos));
  const word = prefix ? prefix[0] : "";
  const from = pos - word.length;
  const dotted = text[from - 1] === ".";
  if (!force && !word && !dotted) return null;
  let items = [];
  if (dotted) {
    items = fuzzy(sym.methods.filter((m) => !/[A-Z]/.test(m.name)), word, (x) => x.name);   // the camelCase twins would only repeat
  } else {
    const locals = [...new Set((text.match(/[A-Za-z_]\w*(?=\s*=[^=])/g) || []))].filter((x) => !topNames.has(x)).map((x) => ({ name: x, kind: "variable", sig: "", doc: "a name from your song" }));
    const kws = [...KEYWORDS].map((x) => ({ name: x, kind: "keyword", sig: "", doc: "" }));
    const builtins = PY_BUILTINS.map((x) => ({ name: x, kind: "builtin", sig: "", doc: "" }));
    let pool = sym.top.filter((t) => !/[A-Z]/.test(t.name) || t.kind === "class").concat(locals, kws, builtins);
    if (info.call) {                               // inside a call: its parameter names, as name=
      const target = lookup(info.call.name, info.call.method);
      if (target && target.sig) {
        const params = target.sig.slice(1, -1).split(",").map((p) => p.trim()).filter((p) => p && !p.startsWith("*"));
        for (const p of params) { const nm = p.split("=")[0].trim(); pool = pool.concat([{ name: nm + "=", kind: "param", sig: p.includes("=") ? "default " + p.split("=").slice(1).join("=") : "", doc: "" }]); }
      }
    }
    items = fuzzy(pool, word, (x) => x.name);
  }
  if (!items.length || (items.length === 1 && items[0].name === word)) return null;
  return { items: items.slice(0, 40), from, to: pos, plain: false };
}

function openAc(force) {
  const c = completions(force);
  if (!c) { closeAc(); return; }
  ac = { items: c.items, sel: 0, from: c.from, to: c.to, open: true, plain: c.plain };
  renderAc();
}
function closeAc() { ac.open = false; acBox.hidden = true; }
function renderAc() {
  if (!ac.open) return;
  acBox.innerHTML = ac.items.map((it, i) =>
    `<div class="item${i === ac.sel ? " sel" : ""}" data-i="${i}"><span class="kind">${esc(it.kind)}</span><b>${esc(it.name)}</b><span class="sig">${esc(it.sig || "")}</span></div>`).join("");
  acBox.hidden = false;
  const pt = caretPixel(ac.from);
  const wrap = $("codewrap").getBoundingClientRect();
  let left = pt.x, top = pt.y + 22;
  const w = Math.min(acBox.offsetWidth || 300, wrap.width - 8);
  if (left + w > wrap.width) left = Math.max(4, wrap.width - w - 4);
  if (top + 260 > wrap.height) top = Math.max(4, pt.y - Math.min(acBox.offsetHeight, 260) - 4);
  acBox.style.left = left + "px"; acBox.style.top = top + "px";
  const sel = acBox.querySelector(".sel"); if (sel) sel.scrollIntoView({ block: "nearest" });
  const it = ac.items[ac.sel];
  if (it && it.kind !== "value") showHelpFor(it, true);
}
function caretPixel(pos) {
  const style = getComputedStyle(ta);
  const m = document.createElement("div");
  m.style.cssText = `position:absolute;visibility:hidden;white-space:pre;font:${style.font};tab-size:4;padding:${style.padding};top:0;left:0;width:${ta.clientWidth}px;`;
  m.textContent = ta.value.slice(0, pos);
  const mark = document.createElement("span"); mark.textContent = "​"; m.appendChild(mark);
  $("codewrap").appendChild(m);
  const x = mark.offsetLeft - ta.scrollLeft, y = mark.offsetTop - ta.scrollTop;
  m.remove();
  return { x, y };
}
function acceptAc(i) {
  const it = ac.items[i != null ? i : ac.sel]; if (!it) return;
  let text = it.name;
  const next = ta.value[ac.to];
  suppressAc = true;
  if (!ac.plain && (it.kind === "function" || it.kind === "method" || it.kind === "control" || it.kind === "class") && next !== "(") {
    const hasParams = it.sig && it.sig.length > 2;
    insertText(text + "()", ac.from, ac.to);
    if (hasParams) { const p = ta.selectionStart - 1; ta.setSelectionRange(p, p); }
  } else {
    insertText(text, ac.from, ac.to);
  }
  suppressAc = false;
  closeAc();
  setTimeout(updateHelpFromCaret, 0);
}
acBox.addEventListener("mousedown", (e) => { const row = e.target.closest(".item"); if (row) { e.preventDefault(); acceptAc(+row.dataset.i); } });

/* ---- a strip under the editor: what the mini-notation string under the cursor plays (parsed on the server, never run) ---- */
const MINI_CALLS = new Set(["mini", "stack", "cat", "seq", "sequence", "fastcat", "slowcat", "timecat", "randcat", "choose_cycles", "chooseCycles", "struct", "mask",
  "fast", "slow", "early", "late", "segment", "ply", "euclid", "chunk", "every", "iter", "degrade_by", "sometimes_by", "off", "arp", "slice", "splice"]);
let previewTimer = null, previewKey = "";
function stringUnderCaret() {                                 // {text} of the one-line string the cursor is in, if it is a pattern
  const text = ta.value, pos = caret(), info = analyze(text, pos);
  if (!info.inStr || info.inStr.triple || !info.call) return null;
  const name = info.call.name, known = (S.symbols && S.symbols.controls) || [];
  if (!MINI_CALLS.has(name) && !known.includes(name) && !/^d\d+$/.test(name)) return null;
  if (["scale", "vowel", "kit", "bank"].includes(name)) return null;
  const q = info.inStr.quote;
  let end = pos;
  while (end < text.length && text[end] !== q && text[end] !== "\n") { if (text[end] === "\\") end++; end++; }
  if (text[end] !== q) return null;                           // not closed on this line: nothing to preview yet
  return { text: text.slice(info.inStr.start, end), name };
}
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(showPreview, 150);
}
async function showPreview() {
  const box = $("mini-preview"), found = stringUnderCaret();
  if (!found || !found.text.trim()) { box.hidden = true; previewKey = ""; return; }
  const cycles = /[<\/]/.test(found.text) ? 4 : 1;
  const key = cycles + "|" + found.text;
  if (key === previewKey && !box.hidden) return;
  previewKey = key;
  let r;
  try { r = await api("/api/mini", { text: found.text, cycles }); } catch (e) { box.hidden = true; return; }
  if (key !== previewKey) return;                              // the cursor moved on while we asked
  box.hidden = false; box.classList.toggle("bad", !!r.error);
  if (r.error) { box.innerHTML = `<div class="mp-title"><span>${esc(r.error)}</span></div>`; return; }
  const lanes = Math.max(r.lanes, 1), lane = 15;
  let html = `<div class="mp-title"><span>${esc(found.name)}(&hellip;): ${r.events.length} event${r.events.length === 1 ? "" : "s"}</span>` +
             `<span>${r.cycles} cycle${r.cycles === 1 ? "" : "s"}</span></div><div class="mp-track" style="height:${lanes * lane + 2}px">`;
  for (let c = 1; c < r.cycles; c++) html += `<div class="mp-cycle" style="left:${(c / r.cycles) * 100}%"></div>`;
  for (const e of r.events) {
    const w = Math.max(((e.b - e.a) / r.cycles) * 100, 0.4);
    html += `<div class="mp-ev" title="${esc(e.v)}" style="left:${(e.a / r.cycles) * 100}%;width:${w}%;top:${1 + e.l * lane}px;height:${lane - 1}px">${esc(e.v)}</div>`;
  }
  box.innerHTML = html + "</div>";
}

/* ---- signature / help under the caret ---- */
function updateHelpFromCaret() {
  if (!S.symbols) return;
  const text = ta.value, pos = caret();
  const info = analyze(text, pos);
  if (!info.inStr && info.call) {
    const sym = lookup(info.call.name, info.call.method);
    if (sym) { showHelpFor(sym, false, info.call.commas); return; }
  }
  const left = /[A-Za-z_]\w*$/.exec(text.slice(0, pos)), right = /^\w*/.exec(text.slice(pos));
  const word = (left ? left[0] : "") + right[0];
  if (word) {
    const dotted = text[pos - (left ? left[0].length : 0) - 1] === ".";
    const sym = lookup(word, dotted); if (sym) showHelpFor(sym, false);
  }
}
function showHelpFor(sym, fromAc, argIndex) {
  if (!$("panel-help") || $("panel-help").hidden) return;
  $("help-search").value = "";
  let sig = sym.sig || "";
  if (sig && argIndex != null) {
    const parts = sig.slice(1, -1).split(/,\s*/);
    sig = "(" + parts.map((p, i) => i === argIndex ? `<span class="arg cur">${esc(p)}</span>` : esc(p)).join(", ") + ")";
  } else sig = esc(sig);
  $("help-body").innerHTML = `<div class="h-title">${esc(sym.name)}${sig}<span class="h-kind">${esc(sym.kind)}</span></div>` +
    `<div class="h-doc">${esc(sym.doc || "No description yet. See the Guide tab.")}</div>`;
}

/* ---- keys ---- */
function currentBlock() {
  const text = ta.value, pos = caret();
  const lines = text.split("\n");
  const cur = lineCol(pos).line - 1;
  let a = cur, b = cur;
  if (!lines[cur].trim()) return null;
  while (a > 0 && lines[a - 1].trim()) a--;
  while (b < lines.length - 1 && lines[b + 1].trim()) b++;
  return { first: a + 1, last: b + 1, code: lines.slice(a, b + 1).join("\n") };
}
function onKey(e) {
  const ctrl = e.ctrlKey || e.metaKey;
  if (ac.open) {
    if (e.key === "ArrowDown") { e.preventDefault(); ac.sel = (ac.sel + 1) % ac.items.length; renderAc(); return; }
    if (e.key === "ArrowUp") { e.preventDefault(); ac.sel = (ac.sel - 1 + ac.items.length) % ac.items.length; renderAc(); return; }
    if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); acceptAc(); return; }
    if (e.key === "Escape") { e.preventDefault(); closeAc(); return; }
  }
  if (ctrl && e.key === "Enter") { e.preventDefault(); e.shiftKey ? runAll() : runBlock(); return; }
  if (ctrl && e.key === ".") { e.preventDefault(); doHush(); return; }
  if (ctrl && (e.key === "s" || e.key === "S")) { e.preventDefault(); saveFile(); return; }
  if (ctrl && e.shiftKey && e.key === " ") { e.preventDefault(); $("btn-play").click(); return; }     // play/pause while typing
  if (ctrl && e.key === " ") { e.preventDefault(); openAc(true); return; }
  if (e.key === "Escape" && !ac.open) { ta.blur(); return; }                                            // leave the editor: Space then plays/pauses
  if (ctrl && e.key === "/") { e.preventDefault(); toggleComment(); return; }
  if (e.key === "F1") { e.preventDefault(); setTab("help"); updateHelpFromCaret(); return; }
  if (e.key === "Tab") { e.preventDefault(); indent(e.shiftKey); return; }
  if (e.key === "Enter" && !ctrl) { e.preventDefault(); autoIndent(); return; }
  // paired brackets and quotes
  const pairs = { "(": ")", "[": "]", "{": "}", '"': '"', "'": "'" };
  const sel = ta.selectionStart !== ta.selectionEnd;
  if (!ctrl && !e.altKey && e.key.length === 1) {
    const pos = caret(), next = ta.value[pos] || "", prev = ta.value[pos - 1] || "";
    if (")]}\"'".includes(e.key) && next === e.key && !sel) { e.preventDefault(); ta.setSelectionRange(pos + 1, pos + 1); return; }
    if (pairs[e.key] && !sel) {
      const info = analyze(ta.value, pos);
      const quote = e.key === '"' || e.key === "'";
      if (quote && (info.inStr || /\w/.test(prev))) return;           // inside a string or after a word: just the character
      if (!next || /[\s)\]},:;]/.test(next)) { e.preventDefault(); insertText(e.key + pairs[e.key]); ta.setSelectionRange(pos + 1, pos + 1); return; }
    }
    if (pairs[e.key] && sel) {                                        // wrap the selection
      e.preventDefault();
      const a = ta.selectionStart, b = ta.selectionEnd, text = ta.value.slice(a, b);
      insertText(e.key + text + pairs[e.key], a, b); ta.setSelectionRange(a + 1, a + 1 + text.length); return;
    }
  }
  if (e.key === "Backspace" && !sel) {
    const pos = caret(), prev = ta.value[pos - 1], next = ta.value[pos];
    if (prev && pairs[prev] && pairs[prev] === next) { e.preventDefault(); insertText("", pos - 1, pos + 1); return; }
  }
}
function autoIndent() {
  const text = ta.value, pos = caret();
  const lineStart = text.lastIndexOf("\n", pos - 1) + 1;
  const line = text.slice(lineStart, pos);
  const indentNow = /^[ \t]*/.exec(line)[0];
  const extra = /:\s*$/.test(line) || /[(\[{]\s*$/.test(line) ? "    " : "";
  const next = text[pos] || "";
  if (/[)\]}]/.test(next) && extra) { insertText("\n" + indentNow + extra + "\n" + indentNow); const p = pos + 1 + indentNow.length + extra.length; ta.setSelectionRange(p, p); return; }
  insertText("\n" + indentNow + extra);
}
function indent(back) {
  const a = ta.selectionStart, b = ta.selectionEnd, text = ta.value;
  if (a === b && !back) { insertText("    "); return; }
  const start = text.lastIndexOf("\n", a - 1) + 1;
  let end = text.indexOf("\n", b); if (end < 0) end = text.length;
  const block = text.slice(start, end).split("\n");
  const out = block.map((l) => back ? l.replace(/^( {1,4}|\t)/, "") : "    " + l).join("\n");
  insertText(out, start, end);
  ta.setSelectionRange(start, start + out.length);
}
function toggleComment() {
  const a = ta.selectionStart, b = ta.selectionEnd, text = ta.value;
  const start = text.lastIndexOf("\n", a - 1) + 1;
  let end = text.indexOf("\n", b); if (end < 0) end = text.length;
  const lines = text.slice(start, end).split("\n");
  const all = lines.every((l) => !l.trim() || l.trim().startsWith("#"));
  const out = lines.map((l) => !l.trim() ? l : all ? l.replace(/^(\s*)# ?/, "$1") : l.replace(/^(\s*)/, "$1# ")).join("\n");
  insertText(out, start, end);
  ta.setSelectionRange(start, start + out.length);
}
ta.addEventListener("keydown", onKey);
ta.addEventListener("input", (e) => {
  onEdit(); schedulePreview();
  const pos = caret(), ch = ta.value[pos - 1] || "";
  if (suppressAc || (e && /^history/.test(e.inputType || ""))) { closeAc(); updateStatus(); return; }   // undo/redo: no popup
  if (/[\w.]/.test(ch) || (analyze(ta.value, pos).inStr && /[\s\[<(,:]/.test(ch))) openAc(false); else closeAc();
  updateStatus(); updateHelpFromCaret();
});
ta.addEventListener("click", () => { closeAc(); updateStatus(); updateHelpFromCaret(); schedulePreview(); });
ta.addEventListener("keyup", (e) => { if (!["ArrowDown", "ArrowUp", "Enter", "Tab", "Escape"].includes(e.key) || !ac.open) { if (e.key.startsWith("Arrow") || e.key === "Home" || e.key === "End") { closeAc(); updateStatus(); updateHelpFromCaret(); schedulePreview(); } } });
ta.addEventListener("blur", () => setTimeout(closeAc, 150));
ta.addEventListener("focus", schedulePreview);

function updateStatus() {
  const lc = lineCol(caret());
  const all = S.diags.concat(S.runError ? [S.runError] : []);
  const here = all.filter((d) => d.line <= lc.line && (d.end_line || d.line) >= lc.line)
    .sort((a, b) => (a.severity === "error" ? 0 : 1) - (b.severity === "error" ? 0 : 1))[0];
  const el = $("editor-status");
  el.className = here ? here.severity : "";
  el.textContent = `Ln ${lc.line}, Col ${lc.col + 1}` + (here ? `   ${here.severity}: ${here.message}` : "   Ctrl+Enter runs the block, Ctrl+Shift+Enter runs everything");
}

/* ---- running, saving ---- */
function flash(first, last) {
  for (let l = first; l <= last; l++) { const el = gutter.querySelector(`.ln[data-l="${l}"]`); if (el) el.classList.add("ran"); }
  setTimeout(() => gutter.querySelectorAll(".ran").forEach((el) => el.classList.remove("ran")), 60);
}
async function run(code, mode, firstLine) {
  setTab("console", true);
  const snapshot = ta.value;                    // playing notes will point into this text
  try {
    const r = await api("/api/run", { code, mode, first_line: firstLine });
    if (r.run_id) {
      S.runTexts[r.run_id] = snapshot;
      const ids = Object.keys(S.runTexts).map(Number).sort((a, b) => a - b);
      while (ids.length > 40) delete S.runTexts[ids.shift()];
    }
    if (r.output) log(r.output.replace(/\n$/, ""), "dim");
    if (r.ok) {
      S.runError = null;
      log(`ran ${mode === "all" ? "the whole file" : "lines " + firstLine + "–" + (firstLine + code.split("\n").length - 1)}`, "ok");
      flash(firstLine, firstLine + code.split("\n").length - 1);
    } else {
      const e = r.error;
      S.runError = { line: e.line, col: e.col || 0, end_line: e.line, end_col: 200, severity: "error", message: e.message };
      log(e.message + (e.line ? `  (line ${e.line})` : ""), "error");
      if (e.trace) log(e.trace, "dim");
    }
    renderProblems(); scheduleHighlight(); updateStatus();
    if (r.ok && $("tabs").querySelector(".on").dataset.tab === "console") { /* stay on the console to see output */ }
  } catch (err) { log("could not run: " + err.message, "error"); }
}
async function playIfWaiting() {                     // running code from the page is a wish to hear it
  try { const st = await api("/api/state"); if (st.paused) transport("play"); } catch (e) { /* ok */ }
}
async function runAll() { await run(ta.value, "all", 1); playIfWaiting(); }
async function runBlock() {
  if (ta.selectionStart !== ta.selectionEnd) {
    const a = ta.selectionStart, code = ta.value.slice(a, ta.selectionEnd);
    await run(code, "block", lineCol(a).line); return playIfWaiting();
  }
  const b = currentBlock();
  if (!b) { log("put the cursor in a block of code first (blocks are separated by blank lines)", "dim"); return; }
  await run(b.code, "block", b.first); playIfWaiting();
}
async function doHush() {                           // silence at once; press again and everything is back, where it would be
  try {
    const st = await api("/api/transport", { action: "quiet" }); applyState(st);
    log(st.quiet ? "silenced: the song keeps running; Hush again to hear it" : "sound is back", "dim");
  } catch (e) { log(e.message, "error"); }
}
async function saveFile() {
  try {
    const r = await api("/api/save", { text: ta.value, name: S.localName || "" });
    S.dirty = false; S.localName = null; $("filename").textContent = r.saved; $("filename").classList.remove("dirty");
    log("saved " + r.saved, "ok");
    if ($("run-on-save").checked) runAll();
  } catch (e) { log(e.message, "error"); }
}

/* --------------------------------------------------------------------------------------------------- the panels */
function setTab(name, keepIfConsole) {
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  document.querySelectorAll(".panel").forEach((p) => { p.hidden = p.id !== "panel-" + name; });
}
$("tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  setTab(b.dataset.tab);
  if (b.dataset.tab === "guide") loadGuide();
  if (b.dataset.tab === "examples") loadExamples();
  if (b.dataset.tab === "export") loadExport();
  if (b.dataset.tab === "setup") loadSetup();
});

function log(text, kind) {
  const el = document.createElement("div"); el.className = "console-line " + (kind || "");
  el.textContent = text; const p = $("panel-console"); p.appendChild(el); p.scrollTop = p.scrollHeight;
}
function renderProblems() {
  const all = S.diags.concat(S.runError ? [S.runError] : []);
  $("problem-count").textContent = all.length ? `(${all.length})` : "";
  const p = $("panel-problems");
  p.innerHTML = all.length ? all.map((d, i) => `<div class="problem" data-i="${i}"><span class="sev ${d.severity}">${d.severity}</span><span>line ${d.line}</span><span>${esc(d.message)}</span></div>`).join("") : '<div class="console-line dim">No problems found.</div>';
  p._list = all;
}
$("panel-problems").addEventListener("click", (e) => {
  const row = e.target.closest(".problem"); if (!row) return;
  const d = $("panel-problems")._list[+row.dataset.i];
  const starts = lineStarts(ta.value), pos = offsetOf(starts, ta.value, d.line, d.col);
  ta.focus(); ta.setSelectionRange(pos, pos);
  ta.scrollTop = Math.max(0, (d.line - 4) * 20); syncScroll(); updateStatus();
});

/* help list and search */
function renderHelpList(query) {
  const sym = S.symbols; if (!sym) return;
  const all = sym.methods.concat(sym.top.filter((t) => t.kind !== "class")).filter((x) => !/[A-Z]/.test(x.name));
  const seen = new Set(), items = [];
  for (const it of fuzzy(all, query, (x) => x.name + " " + x.doc)) { if (!seen.has(it.name)) { seen.add(it.name); items.push(it); } if (items.length > 80) break; }
  $("help-body").innerHTML = `<div class="h-list">` + items.map((it) =>
    `<div class="row" data-n="${esc(it.name)}"><span class="name">${esc(it.name)}${esc(it.sig || "")}</span><span class="desc">${esc((it.doc || "").slice(0, 140))}</span></div>`).join("") + `</div>`;
}
$("help-search").addEventListener("input", (e) => renderHelpList(e.target.value));
$("help-body").addEventListener("click", (e) => {
  const row = e.target.closest(".row"); if (!row) return;
  const sym = lookup(row.dataset.n, true); if (sym) showHelpFor(sym, false);
});

/* guide */
let guideLoaded = false, guideText = "";
async function loadGuide() {
  if (guideLoaded) return; guideLoaded = true;
  try { guideText = (await api("/api/guide")).text; renderGuide(""); } catch (e) { $("guide-body").textContent = e.message; }
}
function mdInline(s) {
  return esc(s).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
}
function renderGuide(query) {
  if (!guideText) { $("guide-body").innerHTML = "<p>The guide file was not found next to pytidal.</p>"; return; }
  const q = query.trim().toLowerCase();
  const lines = guideText.split("\n"); let html = "", inCode = false, code = [], toc = "", list = false, table = [];
  const flushTable = () => { if (table.length) { html += "<pre>" + esc(table.join("\n")) + "</pre>"; table = []; } };
  const mark = (t) => { if (!q) return t; return t.replace(new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "ig"), (m) => `<mark>${m}</mark>`); };
  for (const line of lines) {
    if (line.startsWith("```")) {
      if (inCode) { html += `<pre><code>${mark(esc(code.join("\n")))}</code></pre>`; code = []; inCode = false; } else { flushTable(); if (list) { html += "</ul>"; list = false; } inCode = true; }
      continue;
    }
    if (inCode) { code.push(line); continue; }
    if (line.startsWith("|")) { table.push(line); continue; } else flushTable();
    const h = /^(#{1,3}) (.*)/.exec(line);
    if (h) { if (list) { html += "</ul>"; list = false; } const id = "g" + h[2].toLowerCase().replace(/[^a-z0-9]+/g, "-"); html += `<h${h[1].length} id="${id}">${mark(mdInline(h[2]))}</h${h[1].length}>`; if (h[1].length === 2) toc += `<a data-id="${id}">${esc(h[2].replace(/^\d+\.\s*/, ""))}</a>`; continue; }
    const li = /^\s*[-*] (.*)/.exec(line);
    if (li) { if (!list) { html += "<ul>"; list = true; } html += `<li>${mark(mdInline(li[1]))}</li>`; continue; }
    if (list && line.trim() === "") { html += "</ul>"; list = false; continue; }
    if (line.trim() === "" || line.trim() === "---") continue;
    html += `<p>${mark(mdInline(line))}</p>`;
  }
  flushTable(); if (list) html += "</ul>";
  $("guide-body").innerHTML = `<div class="guide"><div class="toc">${toc}</div>${html}</div>`;
  if (q) { const first = $("guide-body").querySelector("mark"); if (first) first.scrollIntoView({ block: "center" }); }
}
$("guide-search").addEventListener("input", (e) => renderGuide(e.target.value));
$("guide-body").addEventListener("click", (e) => { const a = e.target.closest(".toc a"); if (a) { const el = document.getElementById(a.dataset.id); if (el) el.scrollIntoView(); } });

/* examples */
let examplesLoaded = false;
async function loadExamples() {
  if (examplesLoaded) return; examplesLoaded = true;
  try {
    const names = await api("/api/examples");
    $("panel-examples").innerHTML = '<div class="console-line dim">Click an example to load it into the editor (your current text is replaced).</div>' + names.map((n) => `<div class="example" data-n="${esc(n)}">${esc(n)}</div>`).join("");
  } catch (e) { $("panel-examples").textContent = e.message; }
}
$("panel-examples").addEventListener("click", async (e) => {
  const row = e.target.closest(".example"); if (!row) return;
  if (S.dirty && !confirm("Replace the text in the editor? Unsaved changes will be lost.")) return;
  const r = await api("/api/example?name=" + encodeURIComponent(row.dataset.n));
  ta.value = r.text; onEdit(); S.dirty = false; $("filename").classList.remove("dirty"); runLint();
});

/* setup: the --doctor report (what is installed, what is missing, how to fix it) and what this session plays through */
async function loadSetup() {
  $("panel-setup").textContent = "checking...";
  let r;
  try { r = await api("/api/doctor"); } catch (e) { $("panel-setup").textContent = e.message; return; }
  const row = (x) => `<tr><td class="st ${x.status}">${x.status === "missing" ? "MISSING" : x.status}</td><td>${esc(x.name)}</td>` +
    `<td>${esc(x.detail)}${x.hint && x.status !== "ok" ? `<div class="hint">&rarr; ${esc(x.hint)}</div>` : ""}</td></tr>`;
  $("panel-setup").innerHTML = `<div class="setup-summary">${r.summary.map((l) => `<div>${esc(l)}</div>`).join("")}</div>` +
    `<table class="setup-table">${row(r.output)}${r.rows.map(row).join("")}</table>` +
    `<div class="dim" style="margin-top:6px">The same report is printed by <code>python -m pytidal --doctor</code>. It only looks: nothing is installed or changed.</div>`;
}
async function checkSetup() {                                   // once at the start: say so in the Console when no sound can be heard
  try {
    const r = await api("/api/doctor");
    const missing = r.rows.filter((x) => x.status === "missing");
    if (r.output.status !== "ok") log(`${r.output.detail}: ${r.output.hint} (see the Setup tab)`, "error");
    else if (!r.rows.some((x) => x.name.startsWith("live audio") && x.status === "ok" && !/not needed/.test(x.detail))) log("no audio output was found: see the Setup tab", "error");
    for (const x of missing) log(`${x.name}: ${x.detail} -> ${x.hint}`, "error");
  } catch (e) { /* the report is a help, not a requirement */ }
}

/* export: the same options as the command line, written to a folder next to your song (see pytidal/export.py) */
let exportPoll = null;
async function loadExport() {
  let info;
  try { info = await api("/api/export_info"); } catch (e) { $("panel-export").textContent = e.message; return; }
  const fmtOptions = (selected) => ["wav", "ogg", "flac", "mp3"].map((f) =>
    `<option value="${f}"${f === selected ? " selected" : ""}${info.formats[f] ? "" : " disabled"}>${f}${info.formats[f] ? "" : " (needs soundfile)"}</option>`).join("");
  const secs = info.sections.filter((s) => s[2] != null);
  const sec = (s) => `${esc(s[0])} (${+(s[2] - s[1]).toFixed(2)} cycles)`;
  const total = info.length ? `${+info.length.toFixed(2)} cycles, ${fmt(info.length / info.cps)}` : "length unknown";
  $("panel-export").innerHTML = `<div class="export">
    <fieldset><legend>Name and place</legend>
      <label>Name <input id="ex-name" value="${esc(info.name)}" size="18"></label>
      <div class="dim">Files are written to <code>${esc(info.folder)}${/[\\/]$/.test(info.folder) ? "" : "/"}<span id="ex-name-echo">${esc(info.name)}</span>/</code>; an export with the same name replaces the earlier files.</div>
    </fieldset>
    <fieldset><legend>How much</legend>
      <label><input type="radio" name="ex-len" value="song"${info.length ? " checked" : " disabled"}> Whole song (${total})</label>
      <label><input type="radio" name="ex-len" value="section"${secs.length ? "" : " disabled"}> One section <select id="ex-section">${secs.map((s) => `<option value="${esc(s[0])}">${sec(s)}</option>`).join("")}</select></label>
      <label><input type="radio" name="ex-len" value="loop"${info.loop ? "" : " disabled"}> The looped stretch (${info.loop ? `cycles ${+info.loop[0].toFixed(2)} to ${+info.loop[1].toFixed(2)}` : "none: Shift+drag on the timeline to choose one"})</label>
      <label><input type="radio" name="ex-len" value="cycles"${info.length ? "" : " checked"}> This many cycles <input id="ex-cycles" type="number" min="0.25" max="1024" step="0.25" value="${info.length || 8}" style="width:80px"></label>
    </fieldset>
    <fieldset><legend>What to write</legend>
      <label><input type="checkbox" id="ex-mix" checked> The mix <select id="ex-mixfmt">${fmtOptions("wav")}</select></label>
      <label><input type="checkbox" id="ex-stems"> Stems, one file per track <select id="ex-stemfmt">${fmtOptions("wav")}</select></label>
      <label><input type="checkbox" id="ex-midi"> A MIDI file</label>
      <label><input type="checkbox" id="ex-roll"> The piano roll <select id="ex-rollfmt"><option value="png">png image</option><option value="txt">text</option></select></label>
      <label><input type="checkbox" id="ex-wave"> Waveform picture</label>
      <label><input type="checkbox" id="ex-spec"> Spectrogram picture</label>
    </fieldset>
    <fieldset><legend>Sound</legend>
      <label>Sample rate <select id="ex-sr"><option>22050</option><option selected>44100</option><option>48000</option><option>96000</option></select> Hz</label>
      <label><input type="checkbox" id="ex-float"> 32-bit float (no clipping; 24-bit for flac)</label>
      <label>ogg / mp3 quality <input id="ex-quality" type="number" min="0" max="10" step="1" value="6" style="width:56px"></label>
    </fieldset>
    <fieldset><legend>Loop</legend>
      <label><input type="checkbox" id="ex-loop"> A seamless loop (the tails of the end wrap round over the start)</label>
      <label><input type="checkbox" id="ex-check"> Check the seam for clicks and level jumps</label>
      <label><input type="checkbox" id="ex-tags" checked> Write the loop points into the files</label>
    </fieldset>
    <fieldset><legend>Tracks</legend>
      ${info.tracks.length ? info.tracks.map((t) => `<label><input type="checkbox" class="ex-track" value="${t}" checked> ${t}</label>`).join("") : '<span class="dim">no tracks yet: run d1(...)</span>'}
    </fieldset>
    <div class="export-go"><button id="ex-go"${info.tracks.length ? "" : " disabled"}>Export</button><span id="ex-status" class="dim"></span></div>
    <progress id="ex-progress" max="1" value="0" hidden></progress>
    <div id="ex-log"></div><div id="ex-files"></div></div>`;
  $("ex-name").addEventListener("input", (e) => { $("ex-name-echo").textContent = e.target.value; });
  $("ex-go").addEventListener("click", startExport);
}
async function startExport() {
  const kind = (document.querySelector('input[name="ex-len"]:checked') || {}).value || "song";
  const body = {
    name: $("ex-name").value.trim(), tracks: [...document.querySelectorAll(".ex-track:checked")].map((x) => x.value),
    length: { kind, section: $("ex-section").value, cycles: parseFloat($("ex-cycles").value) },
    mix: $("ex-mix").checked, mix_format: $("ex-mixfmt").value, stems: $("ex-stems").checked, stems_format: $("ex-stemfmt").value,
    midi: $("ex-midi").checked, roll: $("ex-roll").checked ? $("ex-rollfmt").value : null,
    waveform: $("ex-wave").checked, spectrogram: $("ex-spec").checked,
    samplerate: parseInt($("ex-sr").value, 10), float: $("ex-float").checked, quality: parseFloat($("ex-quality").value),
    loop: $("ex-loop").checked, check_loop: $("ex-check").checked, loop_tags: $("ex-tags").checked,
  };
  $("ex-log").textContent = ""; $("ex-files").textContent = "";
  try {
    const { job } = await api("/api/export", body);
    $("ex-go").disabled = true; $("ex-progress").hidden = false; $("ex-progress").value = 0;
    clearInterval(exportPoll);
    exportPoll = setInterval(() => pollExport(job), 400);
  } catch (e) { $("ex-status").textContent = e.message; $("ex-status").className = "err"; }
}
async function pollExport(job) {
  let st;
  try { st = await api("/api/export?id=" + job); } catch (e) { clearInterval(exportPoll); $("ex-status").textContent = e.message; return; }
  if (!$("ex-log")) { clearInterval(exportPoll); return; }
  $("ex-progress").value = st.progress; $("ex-status").className = "dim"; $("ex-status").textContent = st.text;
  $("ex-log").textContent = st.log.join("\n");
  if (st.state === "running") return;
  clearInterval(exportPoll); $("ex-go").disabled = false; $("ex-progress").hidden = true;
  if (st.state === "error") { $("ex-status").textContent = "Could not export: " + st.error; $("ex-status").className = "err"; return; }
  $("ex-status").textContent = "Done. " + st.files.length + " file" + (st.files.length === 1 ? "" : "s") + " in " + st.folder;
  $("ex-files").innerHTML = st.files.map((f) =>
    `<div><a href="/api/download?job=${encodeURIComponent(job)}&file=${encodeURIComponent(f.path)}&t=${encodeURIComponent(TOKEN)}" download>${esc(f.path)}</a> <span class="dim">${(f.size / 1024).toFixed(f.size > 1048576 ? 0 : 1)} KB</span></div>`).join("");
}

$("panel-keys").innerHTML = `<table class="keys-table">
<tr><td><kbd>Ctrl</kbd>+<kbd>Enter</kbd></td><td>run the block under the cursor (blocks are separated by blank lines), or the selection</td></tr>
<tr><td><kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Enter</kbd></td><td>run the whole file</td></tr>
<tr><td><kbd>Ctrl</kbd>+<kbd>Z</kbd> / <kbd>Ctrl</kbd>+<kbd>Y</kbd></td><td>outside the editor: undo / redo the last volume, fader, mute, solo, tempo or loop change (in the editor they undo and redo text)</td></tr>
<tr><td><b>Rec</b> button</td><td>record a MIDI keyboard for the number of cycles next to it; what you played is written at the cursor as <code>note("...")</code> (needs the <code>mido</code> package)</td></tr>
<tr><td><kbd>Ctrl</kbd>+<kbd>.</kbd></td><td>hush: silence everything at once; press again to hear it (nothing is cleared, the song keeps running)</td></tr>
<tr><td><kbd>Space</kbd></td><td>play / pause (when the cursor is not in the editor: press <kbd>Esc</kbd> to leave it, or click the roll)</td></tr>
<tr><td><kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Space</kbd></td><td>play / pause from inside the editor</td></tr>
<tr><td><kbd>Ctrl</kbd>+<kbd>Space</kbd></td><td>show completions (they also appear as you type)</td></tr>
<tr><td><kbd>&uarr;</kbd> <kbd>&darr;</kbd> <kbd>Enter</kbd>/<kbd>Tab</kbd> <kbd>Esc</kbd></td><td>choose, accept, close a completion</td></tr>
<tr><td><kbd>F1</kbd></td><td>help for the word under the cursor (help also follows the cursor inside a call)</td></tr>
<tr><td><kbd>Ctrl</kbd>+<kbd>/</kbd></td><td>comment or uncomment the lines</td></tr>
<tr><td><kbd>Tab</kbd> / <kbd>Shift</kbd>+<kbd>Tab</kbd></td><td>indent / unindent</td></tr>
<tr><td><kbd>Ctrl</kbd>+<kbd>S</kbd></td><td>save the file (and run it, if "run on save" is ticked)</td></tr>
<tr><td>roll: drag a note</td><td>up or down: its pitch; sideways: move it to another step; <kbd>Delete</kbd>: make it a rest; double-click an empty step: add a note</td></tr>
<tr><td>roll: <kbd>Shift</kbd>+click notes</td><td>select several; drag one up or down to move them all, <kbd>Delete</kbd> removes them, <kbd>Esc</kbd> unselects</td></tr>
<tr><td>roll: <b>hear</b> button</td><td>when on, a note is played once as you select it, as you drag it across rows and as you drag its volume (off: silent editing)</td></tr>
<tr><td>roll: drag a note's top edge</td><td>its volume: the number of its <code>gain(...)</code> in the code is rewritten (the cursor shows two arrows on the edge)</td></tr>
<tr><td><kbd>Shift</kbd>+drag on the timeline</td><td>loop that stretch (it is shaded on the timeline and the roll); <kbd>Shift</kbd>+click on the timeline stops looping</td></tr>
<tr><td>drag the pin on the timeline</td><td>scrub through the song (it jumps when you let go; a paused song stays paused). Clicking anywhere on the bar moves the pin there</td></tr>
<tr><td>click the piano roll</td><td>jump there; drag the background to look around; <kbd>Ctrl</kbd>+wheel zooms; the <b>follow</b> button keeps the playhead in view</td></tr>
<tr><td>click a note</td><td>select it: the characters of the code that make it light up in the editor</td></tr>
<tr><td>drag a note</td><td>up or down: change its pitch (the note name in the code changes); sideways: move it to another step of its sequence</td></tr>
<tr><td><kbd>Delete</kbd></td><td>turn the selected note into a rest (<code>~</code>) in the code; <kbd>Esc</kbd> unselects</td></tr>
<tr><td>double-click an empty step</td><td>put a note there (into the highlighted track: click a track's name in the strip below the roll)</td></tr>
</table>`;

/* --------------------------------------------------------------------------------- what is playing, in the text */
// Positions come from the text as it was when the code ran; map them onto the text as it is now, so the highlight
// stays on the right characters while you edit (anything inside the edited stretch is simply not shown).
function mapOffset(oldText, newText, off) {
  if (oldText === newText) return off;
  const lo = Math.min(oldText.length, newText.length);
  let p = 0; while (p < lo && oldText[p] === newText[p]) p++;
  let s = 0; while (s < lo - p && oldText[oldText.length - 1 - s] === newText[newText.length - 1 - s]) s++;
  if (off <= p) return off;
  if (off >= oldText.length - s) return off + (newText.length - oldText.length);
  return null;
}
function updatePlaying(force) {
  const st = S.st, cur = ta.value;
  let ranges = [], section = null;
  if (st && !st.paused) {
    const startsCache = {};
    for (const [run, line, c0, c1] of S.activeRaw) {
      const snap = S.runTexts[run]; if (snap == null) continue;
      const starts = startsCache[run] || (startsCache[run] = lineStarts(snap));
      if (line - 1 >= starts.length) continue;
      const a = mapOffset(snap, cur, starts[line - 1] + c0), b = mapOffset(snap, cur, starts[line - 1] + c1);
      if (a != null && b != null && b > a) ranges.push([a, b]);
    }
    if (st.sections && st.sections.length) {
      const p = playMapped(estPos(), st);
      const sec = st.sections.find((x) => x[1] <= p && (x[2] == null || p < x[2]));
      if (sec) section = sec[0];
    }
  }
  const sig = JSON.stringify(ranges) + "|" + section;
  if (!force && sig === S.playSig) return;
  S.playSig = sig; S.playRanges = ranges; S.playSection = section;
  scheduleHighlight();
}

/* ---------------------------------------------------------------------------------------------------- transport */
function estPos() {
  const st = S.st; if (!st) return 0;
  if (st.paused) return st.pos;
  return st.pos + ((performance.now() - S.recv) / 1000) * st.cps;
}
function playMapped(pos, st) {                 // where the playhead sits inside the song (loops folded back)
  if (!st.length) return pos;
  if (st.loop_start && pos >= st.length) return st.loop_start + ((pos - st.length) % (st.length - st.loop_start));
  if (!st.loop_start) return pos % st.length;
  return pos;
}
const fmt = (sec) => { sec = Math.max(0, sec); const m = Math.floor(sec / 60), s = Math.floor(sec % 60); return m + ":" + String(s).padStart(2, "0"); };
async function transport(action, cycle, end) {
  try { const st = await api("/api/transport", { action, cycle, end }); applyState(st); } catch (e) { log(e.message, "error"); }
}
$("btn-play").onclick = () => transport(S.st && !S.st.paused ? "pause" : "play");   // before the first state arrives, a press means play
$("btn-stop").onclick = () => transport("stop");
$("btn-run-block").onclick = runBlock;
$("btn-run-all").onclick = runAll;
$("btn-hush").onclick = doHush;
$("btn-save").onclick = saveFile;

/* Record: play a MIDI keyboard for a few cycles; what was played is written at the cursor as note("...") (see midi.notes_to_mini) */
$("btn-rec").onclick = async () => {
  const button = $("btn-rec");
  if (button.classList.contains("on")) return;
  const cycles = Math.min(8, Math.max(1, parseFloat($("rec-cycles").value) || 2));
  button.classList.add("on");
  const cps = S.st ? S.st.cps : 0.5, seconds = cycles / cps, steps = parseInt($("rec-steps").value, 10) || 16;
  try {
    await api("/api/record", { check: true });                     // no keyboard or no mido: say so before the count-in
    if ($("rec-count").checked) {                                  // four clicks, one per quarter note, then the take starts
      const beat = 250 / cps;
      for (let i = 4; i >= 1; i--) {
        button.textContent = `Count ${i}`;
        api("/api/audition", { s: "hh", gain: i === 4 ? 1 : 0.6, duration: 0.1 }).catch(() => { /* a silent click is fine */ });
        await new Promise((resolve) => setTimeout(resolve, beat));
      }
    }
    button.textContent = "Recording...";
    log(`recording ${cycles} cycle${cycles === 1 ? "" : "s"} (${seconds.toFixed(1)} s): play your keyboard now`, "ok");
    const r = await api("/api/record", { cycles, steps });
    if (!r.notes) { log("no notes were played, so nothing was written", "dim"); return; }
    insertText(r.code, ta.selectionStart, ta.selectionEnd);
    log(`recorded ${r.notes} note${r.notes === 1 ? "" : "s"}: ${r.code}`, "ok");
  } catch (e) { log("could not record: " + e.message, "error"); }
  finally { button.classList.remove("on"); button.textContent = "Rec"; }
};

/* open a song: the files of the song's folder, or any .py file from this computer */
function loadIntoEditor(text, name) {
  ta.value = text; onEdit(); S.dirty = false; $("filename").classList.remove("dirty");
  $("filename").textContent = name; R.sel = null; S.selRanges = []; runLint(); updateStatus(); scheduleHighlight(); ta.scrollTop = 0;
}
async function openSong(name) {
  if (S.dirty && !confirm("The code in the editor has changes that are not saved. Open another song anyway?")) return;
  try {
    const f = await api("/api/open", { name });
    loadIntoEditor(f.text, f.path); S.localName = null;
    if (f.run_id) S.runTexts[f.run_id] = f.ran_text;
    if (f.output) log(f.output.replace(/\n$/, ""), "dim");
    if (f.ok) { S.runError = null; log(`opened ${f.path}: press play (Space) to listen`, "ok"); }
    else { S.runError = f.error; log(`${f.path}: ${f.error.message} (line ${f.error.line})`, "error"); }
    R.data = null; renderProblems();
  } catch (e) { log("could not open: " + e.message, "error"); }
}
$("btn-new").onclick = async () => {
  if (S.dirty && !confirm("The code in the editor has changes that are not saved. Start a new song anyway?")) return;
  const name = (prompt("Name of the new song (letters, digits, spaces, - and _):", "my song") || "").trim();
  if (!name) return;
  try {
    const f = await api("/api/new", { name });
    loadIntoEditor(f.text, f.path); S.localName = null;
    if (f.run_id) S.runTexts[f.run_id] = f.ran_text;
    S.runError = null; R.data = null; renderProblems();
    log(`started ${f.path}: press play (Space) to listen, then change something and run the block (Ctrl+Enter)`, "ok");
  } catch (e) { log("could not start a new song: " + e.message, "error"); }
};
function closeOpenMenu() { const m = document.getElementById("open-menu"); if (m) m.remove(); }
$("btn-open").onclick = async (e) => {
  e.stopPropagation();
  if (document.getElementById("open-menu")) return closeOpenMenu();
  let info = { files: [], folder: "", current: null };
  try { info = await api("/api/songs"); } catch (err) { /* only the file picker then */ }
  const menu = document.createElement("div"); menu.id = "open-menu";
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  menu.innerHTML = `<div class="dim">Songs in ${esc(info.folder)}</div>` +
    (info.files.length ? info.files.map((f) => `<button data-f="${esc(f)}"${f === info.current ? ' class="cur"' : ""}>${esc(f)}</button>`).join("") : '<div class="dim">no .py files here</div>') +
    '<button data-browse="1" class="browse">Browse this computer…</button>';
  const r = $("btn-open").getBoundingClientRect();
  menu.style.top = r.bottom + 4 + "px"; menu.style.right = Math.max(8, innerWidth - r.right) + "px";
  document.body.appendChild(menu);
  menu.addEventListener("click", (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    closeOpenMenu();
    if (b.dataset.browse) $("open-file").click(); else openSong(b.dataset.f);
  });
};
document.addEventListener("click", (e) => { if (!e.target.closest("#open-menu")) closeOpenMenu(); });
$("btn-rec-opts").onclick = (e) => {                                    // the recording options live in a small popover
  e.stopPropagation();
  const menu = $("rec-menu");
  if (!menu.hidden) { menu.hidden = true; return; }
  const r = $("btn-rec-opts").getBoundingClientRect();
  menu.style.top = r.bottom + 4 + "px"; menu.style.left = Math.max(8, Math.min(r.left, innerWidth - 200)) + "px";
  menu.hidden = false;
};
document.addEventListener("click", (e) => { if (!e.target.closest("#rec-menu")) $("rec-menu").hidden = true; });
$("open-file").addEventListener("change", async (e) => {
  const file = e.target.files[0]; e.target.value = ""; if (!file) return;
  if (S.dirty && !confirm("The code in the editor has changes that are not saved. Open another song anyway?")) return;
  if (file.size > 2e6) return log("that file is too big to be a song", "error");
  const text = await file.text();
  loadIntoEditor(text, file.name);
  S.localName = file.name.replace(/\.py$/i, ""); S.dirty = true; $("filename").classList.add("dirty");
  log(`loaded ${file.name} from your computer. Run all (Ctrl+Shift+Enter) to hear it; Save writes it next to the other songs.`, "ok");
});
function sectionJump(dir) {
  const st = S.st; if (!st || !st.sections.length) return;
  const p = playMapped(estPos(), st);
  const starts = st.sections.map((s) => s[1]);
  let idx = 0; for (let i = 0; i < starts.length; i++) if (starts[i] <= p + 0.001) idx = i;
  if (dir < 0 && p - starts[idx] > 0.5) idx = idx; else idx = idx + dir;
  idx = (idx + starts.length) % starts.length;
  transport("seek", starts[idx]);
}
$("btn-prev").onclick = () => sectionJump(-1);
$("btn-next").onclick = () => sectionJump(1);
const setCps = async (cps) => applyState(await api("/api/cps", { cps }));
const bpmText = (cps) => Math.round(cps * 240) + " bpm";
$("cps").addEventListener("change", async (e) => {
  const from = S.st ? S.st.cps : null, to = parseFloat(e.target.value);
  try {
    await setCps(to);
    if (from != null && Math.abs(from - to) > 1e-6) remember(`tempo ${bpmText(from)} to ${bpmText(to)}`, () => setCps(from), () => setCps(to));
  } catch (err) { log(err.message, "error"); }
});
/* Tap tempo: tap the button on the beat (a quarter note); the tempo is the average gap of the last taps. A run of taps is one undo step. */
let taps = [], tapFrom = null, tapTo = null, tapTimer = null;
$("btn-tap").onclick = () => {
  const now = performance.now();
  if (taps.length && now - taps[taps.length - 1] > 2000) taps = [];
  taps = [...taps, now].slice(-6);
  if (taps.length < 2 || !S.st) return;
  const gap = (taps[taps.length - 1] - taps[0]) / (taps.length - 1);                // milliseconds per beat
  const cps = Math.min(5, Math.max(0.05, Math.round(60000 / gap / 240 * 100) / 100));
  if (tapFrom === null) tapFrom = S.st.cps;
  tapTo = cps; setCps(cps).catch((err) => log(err.message, "error"));
  clearTimeout(tapTimer);
  tapTimer = setTimeout(() => {
    const from = tapFrom, to = tapTo; tapFrom = null;
    if (Math.abs(from - to) > 1e-6) remember(`tempo ${bpmText(from)} to ${bpmText(to)} (tapped)`, () => setCps(from), () => setCps(to));
  }, 2200);
};

let tracksKey = "";
function renderTracks(st) {
  const key = JSON.stringify(st.tracks.map((t) => [t.name, t.muted, t.soloed, t.audible]));
  if (key !== tracksKey) {
    tracksKey = key;
    $("tracks").innerHTML = st.tracks.length ? st.tracks.map((t, i) =>
      `<div class="track${t.audible ? "" : " silent"}${S.armed === t.name ? " armed" : ""}" data-n="${t.name}"><span class="sw" style="background:${PALETTE[i % PALETTE.length]}"></span>${t.name}` +
      `<button class="m${t.muted ? " on" : ""}" data-act="mute" title="Mute">M</button><button class="s${t.soloed ? " on" : ""}" data-act="solo" title="Solo">S</button>` +
      `<input class="vol" type="range" min="0" max="150" value="100" title="Volume of ${t.name} (double-click: back to 100%)"><span class="pct">100%</span>` +
      `<span class="lvl" title="How loud ${t.name} is right now"><i></i></span></div>`).join("")
      : '<span style="color:var(--dim);font-size:12px">no tracks yet: run d1(...)</span>';
  }
  // the faders show what the server says unless you are holding one
  const tv = (st.volume && st.volume.tracks) || {};
  $("tracks").querySelectorAll(".track").forEach((el) => {
    const input = el.querySelector("input.vol"), v = Math.round((tv[el.dataset.n] != null ? tv[el.dataset.n] : 1) * 100);
    if (document.activeElement !== input) input.value = v;
    el.querySelector(".pct").textContent = v + "%";
  });
  const master = st.volume ? Math.round(st.volume.master * 100) : 100;
  if (document.activeElement !== $("master-volume")) $("master-volume").value = master;
  $("master-volume-label").textContent = master + "%";
  $("master-volume").title = st.volume && !st.volume.available ? "Volume works with the audio sinks (--sink audio or pulse)" : "Master volume";
}
function meterWidth(x) { return Math.max(0, Math.min(1, (20 * Math.log10(x + 1e-6) + 54) / 54)); }
function updateTrackMeters(levels) {
  $("tracks").querySelectorAll(".track").forEach((el) => {
    const x = (levels && levels[el.dataset.n]) || 0, bar = el.querySelector(".lvl i"), w = meterWidth(x);
    bar.style.width = (w * 100).toFixed(0) + "%";
    bar.className = x > 0.9 ? "hot" : x > 0.5 ? "warm" : "";
  });
}
/* Undo and redo for what the editor's own undo does not cover: the master volume, the faders, mute and solo, loops.
   Each change leaves a pair of functions (how to go back, how to do it again); Ctrl+Z / Ctrl+Y run them when the
   cursor is not in the text (in the editor, Ctrl+Z undoes text as usual). */
const H = { undo: [], redo: [] };
function remember(label, back, again) {
  H.undo.push({ label, back, again }); if (H.undo.length > 100) H.undo.shift();
  H.redo = [];
}
async function stepHistory(from, to, verb) {
  const item = from.pop();
  if (!item) { log(`nothing to ${verb}`, "dim"); return; }
  try { await (verb === "undo" ? item.back() : item.again()); to.push(item); log(`${verb === "undo" ? "undone" : "redone"}: ${item.label}`, "dim"); }
  catch (e) { log(`could not ${verb}: ${e.message}`, "error"); }
}
const undoLast = () => stepHistory(H.undo, H.redo, "undo"), redoLast = () => stepHistory(H.redo, H.undo, "redo");
document.addEventListener("keydown", (e) => {
  const t = e.target, typing = t === ta || (t.tagName === "INPUT" && !["range", "checkbox", "radio", "button"].includes(t.type)) || t.tagName === "SELECT";
  if (typing || !(e.ctrlKey || e.metaKey) || e.altKey) return;
  const key = e.key.toLowerCase();
  if (key === "z" && !e.shiftKey) { e.preventDefault(); undoLast(); }
  else if (key === "y" || (key === "z" && e.shiftKey)) { e.preventDefault(); redoLast(); }
});
const volumeOf = (track) => { const v = S.st && S.st.volume; return !v ? 1 : track == null ? v.master : (v.tracks[track] != null ? v.tracks[track] : 1); };
const setVolumeNow = (track, value) => api("/api/volume", { track, value }).then(applyState);
const faderName = (track) => track == null ? "master volume" : `volume of ${track}`;
let faderFrom = null;                               // where a fader was when its drag began
function faderStarts(track) { if (!faderFrom || faderFrom.track !== track) faderFrom = { track, value: volumeOf(track) }; }
function faderDone(track, now) {
  const from = faderFrom; faderFrom = null;
  if (!from || from.track !== track || Math.abs(from.value - now) < 0.005) return;
  remember(`${faderName(track)} ${Math.round(from.value * 100)}% to ${Math.round(now * 100)}%`,
           () => setVolumeNow(track, from.value), () => setVolumeNow(track, now));
}
function resetFader(track) {
  const was = volumeOf(track); if (was === 1) return;
  remember(`${faderName(track)} ${Math.round(was * 100)}% to 100%`, () => setVolumeNow(track, was), () => setVolumeNow(track, 1));
}
let volTimer = null;
function sendVolume(track, value) {
  clearTimeout(volTimer);
  volTimer = setTimeout(() => { api("/api/volume", { track, value }).then(applyState).catch((e) => log(e.message, "error")); }, 40);
}
$("master-volume").addEventListener("input", (e) => { faderStarts(null); $("master-volume-label").textContent = e.target.value + "%"; sendVolume(null, e.target.value / 100); });
$("master-volume").addEventListener("change", (e) => faderDone(null, e.target.value / 100));
$("master-volume").addEventListener("dblclick", (e) => { faderFrom = null; resetFader(null); e.target.value = 100; sendVolume(null, 1); });
$("tracks").addEventListener("input", (e) => {
  const input = e.target.closest("input.vol"); if (!input) return;
  const el = input.closest(".track"); faderStarts(el.dataset.n); el.querySelector(".pct").textContent = input.value + "%";
  sendVolume(el.dataset.n, input.value / 100);
});
$("tracks").addEventListener("change", (e) => {
  const input = e.target.closest("input.vol"); if (input) faderDone(input.closest(".track").dataset.n, input.value / 100);
});
$("tracks").addEventListener("dblclick", (e) => {
  const input = e.target.closest("input.vol"); if (!input) return;
  const track = input.closest(".track").dataset.n; faderFrom = null; resetFader(track);
  input.value = 100; sendVolume(track, 1);
});
$("tracks").addEventListener("click", async (e) => {
  const btn = e.target.closest("button");
  if (!btn) {
    const chip = e.target.closest(".track");
    if (chip && !e.target.closest("input")) { S.armed = S.armed === chip.dataset.n ? null : chip.dataset.n; tracksKey = ""; renderTracks(S.st); }
    return;
  }
  const name = btn.closest(".track").dataset.n, on = !btn.classList.contains("on");
  const path = btn.dataset.act === "mute" ? "/api/mute" : "/api/solo", change = (value) => api(path, { track: name, on: value }).then(applyState);
  try { await change(on); remember(`${btn.dataset.act} of ${name} ${on ? "on" : "off"}`, () => change(!on), () => change(on)); }
  catch (err) { log(err.message, "error"); }
});

function applyState(st) {
  S.st = st; S.recv = performance.now();
  S.stKey = JSON.stringify([st.version, st.paused, st.pos, st.cps, st.loop, st.loop_start, st.length, st.sections, st.quiet,
                            st.tracks.map((t) => [t.name, t.audible])]);
  $("btn-play").innerHTML = st.paused ? "&#9654;" : "&#10074;&#10074;";
  $("btn-play").classList.toggle("playing", !st.paused);
  $("btn-hush").classList.toggle("on", !!st.quiet); $("btn-hush").textContent = st.quiet ? "Silenced" : "Hush";
  if (document.activeElement !== $("cps")) { $("cps").value = st.cps.toFixed(2); }
  $("bpm").textContent = Math.round(st.cps * 240) + " bpm";
  $("where").textContent = st.where || "";
  if (st.file) $("filename").textContent = st.file;
  renderTracks(st);
}

/* ------------------------------------------------------------------------------------------------------ timeline */
const tl = $("tl"), tlc = tl.getContext("2d");
/* Drawing only when something changed: each canvas remembers a key of what it last showed (size, state, view, selection,
   the playhead while playing) and skips the frame when the key is the same, so a paused page uses next to no CPU. */
let cssCache = null, cssStamp = 0, tlKey = "", rollKey = "", meterKey = null;
S.draws = { timeline: 0, roll: 0, meters: 0, frames: 0 };            // how often each canvas really painted (see PYTIDAL_DEBUG)
function cssv() { return cssCache || (cssCache = getComputedStyle(document.documentElement)); }   // a live object: values follow the theme
try { matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { cssStamp++; }); } catch (e) { /* old browsers */ }
function fitCanvas(c) {
  const r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  const w = Math.max(1, Math.round(r.width * dpr)), h = Math.max(1, Math.round(r.height * dpr));
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  const ctx = c.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { w: r.width, h: r.height, ctx };
}
const TL_BAND = 24;                              // the top part of the timeline: section names; below it: the ruler
let tlDrag = null;                               // {cycle} while the pin is being moved
let tlRegion = null;                             // {from, to} while a stretch to loop is being dragged out (Shift+drag)
function tlRange(st) {
  if (st.length) return [0, st.length];
  const a = Math.floor(estPos() / 16) * 16; return [a, a + 16];
}
function tlCycleAt(clientX) {
  const st = S.st; if (!st) return 0;
  const r = tl.getBoundingClientRect(), [a, b] = tlRange(st);
  const f = Math.min(1, Math.max(0, (clientX - r.left) / r.width));
  return Math.round((a + f * (b - a)) * 16) / 16;
}
function drawTimeline() {
  const { w, h, ctx } = fitCanvas(tl); const st = S.st;
  const key = [w, h, devicePixelRatio, cssStamp, S.stKey, !st ? "" : st.paused ? st.pos : estPos().toFixed(3),
               tlDrag ? tlDrag.cycle : "", tlRegion ? tlRegion.from + ":" + tlRegion.to : ""].join("|");
  if (key === tlKey) return;
  tlKey = key; S.draws.timeline++;
  const css = cssv();
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = css.getPropertyValue("--panel2"); ctx.fillRect(0, 0, w, h);
  if (!st) return;
  const pos = estPos();
  const [a, b] = tlRange(st);
  const x = (c) => ((c - a) / (b - a)) * w;
  // section names in the top band, never touching the ruler below
  ctx.textBaseline = "middle"; ctx.font = "11px system-ui";
  (st.sections || []).forEach((s, i) => {
    const end = s[2] != null ? s[2] : b;
    const x0 = x(s[1]), x1 = x(end);
    ctx.fillStyle = `hsla(${(i * 67) % 360}, 45%, 45%, 0.40)`; ctx.fillRect(x0, 0, Math.max(x1 - x0 - 1, 1), TL_BAND);
    ctx.save(); ctx.beginPath(); ctx.rect(x0, 0, Math.max(x1 - x0 - 2, 1), TL_BAND); ctx.clip();
    ctx.fillStyle = css.getPropertyValue("--text"); ctx.fillText(s[0], x0 + 6, TL_BAND / 2 + 1); ctx.restore();
  });
  const region = tlRegion ? [Math.min(tlRegion.from, tlRegion.to), Math.max(tlRegion.from, tlRegion.to)] : st.loop;
  if (region) {                                                  // the stretch that is looped (or being chosen)
    const x0 = x(Math.max(region[0], a)), x1 = x(Math.min(region[1], b));
    ctx.fillStyle = css.getPropertyValue("--accent"); ctx.globalAlpha = tlRegion ? 0.28 : 0.2; ctx.fillRect(x0, 0, Math.max(x1 - x0, 2), h);
    ctx.globalAlpha = 1; ctx.fillRect(x0, 0, 2, h); ctx.fillRect(Math.max(x1 - 2, x0), 0, 2, h);
    ctx.fillStyle = css.getPropertyValue("--text"); ctx.font = "10px system-ui"; ctx.textBaseline = "middle";
    if (x1 - x0 > 40) ctx.fillText("loop", x0 + 6, h - 6);
  }
  if (st.loop_start) {
    ctx.strokeStyle = css.getPropertyValue("--ok"); ctx.setLineDash([4, 3]); ctx.beginPath();
    ctx.moveTo(x(st.loop_start), 0); ctx.lineTo(x(st.loop_start), h); ctx.stroke(); ctx.setLineDash([]);
  }
  // the ruler: a number at every whole cycle that fits (thinned out when they would touch), a tick at every half cycle
  const ppc = w / (b - a);
  let step = 1; while (step * ppc < 26 && step < 64) step *= 2;
  ctx.fillStyle = css.getPropertyValue("--dim"); ctx.strokeStyle = "rgba(128,128,128,.55)"; ctx.font = "10px system-ui";
  ctx.textBaseline = "alphabetic"; ctx.textAlign = "left";
  const minor = step === 1 ? (ppc >= 60 ? 0.25 : 0.5) : step / 2;           // half cycles, or quarters when there is room
  for (let c = Math.ceil(a / minor) * minor; c <= b + 1e-9; c += minor) {
    const whole = Math.abs(c / step - Math.round(c / step)) < 1e-9;
    const half = Math.abs(c * 2 - Math.round(c * 2)) < 1e-9 && step === 1;
    const px = x(c);
    const len = whole ? 10 : half ? 7 : 4;
    ctx.beginPath(); ctx.moveTo(px + 0.5, h - len); ctx.lineTo(px + 0.5, h); ctx.stroke();
    if (whole && px < w - 12) ctx.fillText(String(Math.round(c)), px + 3, h - 12 + 2);
  }
  // the pin: a head you can grab and a line down through the bar
  const p = tlDrag ? tlDrag.cycle : playMapped(pos, st);
  const px = x(Math.min(Math.max(p, a), b));
  ctx.fillStyle = tlDrag ? css.getPropertyValue("--accent") : "#ffffff";
  ctx.fillRect(px - 1, 0, 2, h);
  ctx.beginPath(); ctx.moveTo(px - 7, 0); ctx.lineTo(px + 7, 0); ctx.lineTo(px + 7, 8); ctx.lineTo(px, 15); ctx.lineTo(px - 7, 8); ctx.closePath(); ctx.fill();
  const total = st.length ? st.length / st.cps : null;
  const shown = tlDrag ? tlDrag.cycle : pos;
  $("clock").textContent = fmt(shown / st.cps) + (total ? " / " + fmt(total) : "") + "  \u00b7 cycle " + shown.toFixed(2);
}
// grab the pin (or anywhere on the bar) and drag; the song jumps when you let go, and a held song stays held
tl.parentElement.addEventListener("mousedown", (e) => {
  if (!S.st) return;
  e.preventDefault();
  if (e.shiftKey) {                                              // Shift+drag: loop a stretch; Shift+click: stop looping
    const c = tlCycleAt(e.clientX);
    tlRegion = { from: c, to: c };
    return;
  }
  tlDrag = { cycle: tlCycleAt(e.clientX) };
  tl.parentElement.style.cursor = "grabbing";
});
window.addEventListener("mousemove", (e) => {
  if (tlDrag) tlDrag.cycle = tlCycleAt(e.clientX);
  if (tlRegion) tlRegion.to = tlCycleAt(e.clientX);
});
window.addEventListener("mouseup", (e) => {
  if (tlRegion) {
    const a = Math.min(tlRegion.from, tlRegion.to), b = Math.max(tlRegion.from, tlRegion.to); tlRegion = null;
    const before = S.st && S.st.loop ? S.st.loop.slice() : null;
    const setLoop = (r) => r ? transport("loop", r[0], r[1]) : transport("unloop");
    if (b - a >= 0.25) {
      setLoop([a, b]); log(`looping cycles ${a} to ${b}`, "dim");
      remember(`loop of cycles ${a} to ${b}`, () => setLoop(before), () => setLoop([a, b]));
    } else if (before) {
      setLoop(null); log("loop stopped", "dim");
      remember("stopping the loop", () => setLoop(before), () => setLoop(null));
    }
    return;
  }
  if (!tlDrag) return;
  const cycle = tlCycleAt(e.clientX); tlDrag = null;
  tl.parentElement.style.cursor = "";
  transport("seek", cycle);
});

/* -------------------------------------------------------------------------------------------------- piano roll */
const rc = $("roll"), R = S.roll;
const LABEL_W = 52;
function rollNeeded(pos) {
  const lo = Math.floor(R.left) - 1, hi = Math.ceil(R.left + R.cycles) + 1;
  return { lo, hi };
}
async function fetchRoll(force) {
  const now = performance.now();
  const { lo, hi } = rollNeeded();
  // the roll never starts before cycle 0, so a view that does (the start of a song) must not ask for it again and again
  const have = R.data && R.version === (S.st ? S.st.version : -1) && Math.max(lo, 0) >= R.from && hi <= R.to;
  if (have && !force) return;
  if (R.fetching || now - R.lastFetch < 250) return;
  R.fetching = true; R.lastFetch = now;
  const span = Math.max(R.cycles * 3, 24), from = Math.max(0, lo - Math.floor(span / 4)), to = from + span;
  try {
    const data = await api(`/api/roll?from=${from}&to=${to}`);
    for (const n of data.notes) if (n.p != null) n.x = data.places[n.p];     // the places are sent once (see pack_places)
    R.data = data; R.from = from; R.to = to; R.version = S.st ? S.st.version : -1; R.stamp = (R.stamp || 0) + 1;
  } catch (e) { /* ignore */ } finally { R.fetching = false; }
}
function drawRoll() {
  const { w, h, ctx } = fitCanvas(rc); const st = S.st;
  const css = cssv();
  if (!st) { ctx.fillStyle = css.getPropertyValue("--panel"); ctx.fillRect(0, 0, w, h); rollKey = ""; return; }
  const pos = estPos();
  if (R._frozenLeft != null) R.left = R._frozenLeft;                  // a note is being dragged: keep the view still
  else if (R.follow) R.left = pos - R.cycles * 0.25;
  if (R.left < 0 && !R.follow) R.left = Math.max(R.left, -0.5);
  fetchRoll(false);
  const msgOn = R.msg && performance.now() < R.msg.until;
  const dragKey = R._drag ? [R._drag.kind, R._drag.moved, R._drag.steps, R._drag.dsemi, R._drag.gain, R._drag.note.a, R._drag.note.k].join(",") : "";
  const key = [w, h, devicePixelRatio, cssStamp, S.stKey, R.data ? R.stamp : -1, R.left, R.cycles, st.paused ? "p" : pos,
               R.sel ? `${R.sel.t}:${R.sel.a}:${R.sel.k}` : "", R.set.map((n) => `${n.t}:${n.a}:${n.k}`).join(","), dragKey,
               msgOn ? R.msg.text : ""].join("|");
  if (key === rollKey) return;                                          // nothing changed since the last frame
  rollKey = key; S.draws.roll++;
  ctx.fillStyle = css.getPropertyValue("--panel"); ctx.fillRect(0, 0, w, h);
  R._rects = [];
  const data = R.data, top = 22, plotW = w - LABEL_W, bottom = h;
  const x = (c) => LABEL_W + ((c - R.left) / R.cycles) * plotW;
  // pitch layout
  const notes = data ? data.notes : [];
  const mel = notes.filter((n) => !n.d), drums = [...new Set(notes.filter((n) => n.d).map((n) => n.k))].sort((a, b) => b - a);
  let lo = 48, hi = 72;
  if (mel.length) { lo = Math.min(...mel.map((n) => n.k)) - 1; hi = Math.max(...mel.map((n) => n.k)) + 1; if (hi - lo < 12) { const m = (hi + lo) / 2; lo = Math.floor(m - 6); hi = Math.ceil(m + 6); } }
  const rows = (mel.length ? hi - lo + 1 : 0) + drums.length + (mel.length && drums.length ? 1 : 0);
  const rowH = Math.min(18, Math.max(3, (bottom - top - 4) / Math.max(rows, 1)));
  const yMel = (k) => top + (hi - k) * rowH;
  const drumTop = top + (mel.length ? (hi - lo + 1) * rowH + rowH : 0);
  R._rows = { top, rowH, lo, hi, drumTop, drums: drums.map((k) => ({ k, label: (notes.find((n) => n.k === k && n.d) || {}).l || "k" + k })), mel: mel.length > 0 };
  // section band
  (st.sections || []).forEach((s, i) => {
    const end = s[2] != null ? s[2] : 1e9; const x0 = Math.max(LABEL_W, x(s[1])), x1 = Math.min(w, x(end));
    if (x1 > x0) { ctx.fillStyle = `hsla(${(i * 67) % 360}, 45%, 45%, 0.25)`; ctx.fillRect(x0, 0, x1 - x0 - 1, 16); ctx.fillStyle = css.getPropertyValue("--text"); ctx.font = "11px system-ui"; ctx.textBaseline = "middle"; ctx.fillText(s[0], x0 + 4, 8); }
  });
  // grid
  const first = Math.floor(R.left), last = Math.ceil(R.left + R.cycles);
  ctx.textBaseline = "alphabetic"; ctx.font = "10px system-ui";
  for (let c = first; c <= last; c++) {
    const gx = x(c); if (gx < LABEL_W || gx > w) continue;
    ctx.strokeStyle = "rgba(128,128,128,.35)"; ctx.beginPath(); ctx.moveTo(gx, 16); ctx.lineTo(gx, bottom); ctx.stroke();
    ctx.fillStyle = css.getPropertyValue("--dim"); ctx.fillText(String(c), gx + 3, 28 - 2);
    if (R.cycles <= 12) for (let q = 1; q < 4; q++) { const qx = x(c + q / 4); ctx.strokeStyle = "rgba(128,128,128,.12)"; ctx.beginPath(); ctx.moveTo(qx, 16); ctx.lineTo(qx, bottom); ctx.stroke(); }
  }
  if (mel.length) for (let k = lo; k <= hi; k++) {
    const y = yMel(k);
    if ([1, 3, 6, 8, 10].includes(k % 12)) { ctx.fillStyle = "rgba(128,128,128,.07)"; ctx.fillRect(LABEL_W, y, plotW, rowH); }
    if (k % 12 === 0) { ctx.strokeStyle = "rgba(128,128,128,.3)"; ctx.beginPath(); ctx.moveTo(LABEL_W, y + rowH); ctx.lineTo(w, y + rowH); ctx.stroke(); ctx.fillStyle = css.getPropertyValue("--dim"); ctx.fillText("c" + (Math.floor(k / 12) - 1), 6, y + rowH - 2); }
  }
  drums.forEach((k, i) => { const y = drumTop + i * rowH; ctx.fillStyle = css.getPropertyValue("--dim"); ctx.fillText((notes.find((n) => n.k === k && n.d) || {}).l || "k" + k, 6, y + rowH - 2); ctx.strokeStyle = "rgba(128,128,128,.12)"; ctx.beginPath(); ctx.moveTo(LABEL_W, y + rowH); ctx.lineTo(w, y + rowH); ctx.stroke(); });
  // notes
  const audible = {}; st.tracks.forEach((t) => { audible[t.name] = t.audible; });
  const tracks = data ? data.tracks : [];
  ctx.save(); ctx.beginPath(); ctx.rect(LABEL_W, 16, plotW, bottom - 16); ctx.clip();
  for (const n of notes) {
    const x0 = x(n.a), x1 = x(n.b); if (x1 < LABEL_W || x0 > w) continue;
    const y = n.d ? drumTop + drums.indexOf(n.k) * rowH : yMel(n.k);
    const name = tracks[n.t], on = audible[name] !== false, playing = pos >= n.a && pos < n.b && !st.paused;
    const volumeDrag = R._drag && R._drag.kind === "gain" && (R._drag.note === n || (R._drag.several && inSet(n))) ? R._drag : null;
    const gv = !volumeDrag ? n.g : volumeDrag.several ? Math.min(2, Math.max(0, n.g + volumeDrag.gain - volumeDrag.note.g))
                                                      : volumeDrag.gain;       // while the volume is dragged, show the new one
    ctx.globalAlpha = (on ? 0.35 + 0.65 * Math.min(gv, 1) : 0.18) + (playing ? 0.25 : 0);
    ctx.fillStyle = PALETTE[n.t % PALETTE.length];
    const bw = n.d ? Math.max(4, Math.min(x1 - x0, rowH + 2)) : Math.max(2, x1 - x0 - 1);
    const full = Math.max(2, rowH - 2), hh = Math.max(2, full * (0.4 + 0.6 * Math.min(gv, 1)));   // a louder note is a taller bar
    ctx.fillRect(x0, y + 1 + (full - hh) / 2, bw, hh);
    R._rects.push({ x0, x1: x0 + Math.max(bw, 6), y0: y, y1: y + rowH, note: n });
    if ((R.sel && R.sel.t === n.t && R.sel.a === n.a && R.sel.k === n.k) || inSet(n)) {   // the selected notes: an outline
      ctx.globalAlpha = 1; ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 1.5; ctx.strokeRect(x0 - 1, y, Math.max(bw, 6) + 2, rowH);
    }
    if (!n.d && bw > 22 && rowH > 9) { ctx.globalAlpha = 0.9; ctx.fillStyle = "#000"; ctx.font = "9px system-ui"; ctx.fillText(n.l, x0 + 2, y + rowH - 4); }
    if (volumeDrag && volumeDrag.moved) {                                    // the number being set, above the note
      ctx.globalAlpha = 1; ctx.fillStyle = "#fff"; ctx.font = "11px system-ui";
      ctx.fillText(gv.toFixed(2), x0, y - 3);
    }
  }
  // the note being dragged: where it would land
  if (R._drag && R._drag.moved && R._drag.kind !== "gain") {
    const n = R._drag.note, w0 = Math.max(n.b - n.a, 1 / 64);
    const gx = x(n.a + R._drag.steps * w0), gy = (n.d ? drumTop + drums.indexOf(n.k) * rowH : yMel(n.k)) - R._drag.dsemi * rowH;
    ctx.globalAlpha = 0.85; ctx.fillStyle = PALETTE[n.t % PALETTE.length];
    ctx.fillRect(gx, gy + 1, Math.max(4, x(n.b) - x(n.a) - 1), Math.max(2, rowH - 2));
    ctx.strokeStyle = "#fff"; ctx.setLineDash([3, 2]); ctx.strokeRect(gx - 0.5, gy + 0.5, Math.max(4, x(n.b) - x(n.a) - 1) + 1, Math.max(2, rowH - 2)); ctx.setLineDash([]);
  }
  ctx.restore(); ctx.globalAlpha = 1;
  if (st.loop) {                                                 // the looped stretch, shaded
    const lx0 = Math.max(x(st.loop[0]), LABEL_W), lx1 = Math.min(x(st.loop[1]), w);
    if (lx1 > lx0) { ctx.fillStyle = css.getPropertyValue("--accent"); ctx.globalAlpha = 0.1; ctx.fillRect(lx0, 16, lx1 - lx0, bottom - 16); ctx.globalAlpha = 1; }
  }
  // playhead
  const px = x(pos);
  if (px >= LABEL_W && px <= w) { ctx.fillStyle = "#fff"; ctx.fillRect(px - 1, 0, 2, bottom); ctx.beginPath(); ctx.moveTo(px - 5, 0); ctx.lineTo(px + 5, 0); ctx.lineTo(px, 7); ctx.fill(); }
  const msg = R.msg && performance.now() < R.msg.until ? R.msg : null;
  $("roll-info").style.color = msg && msg.error ? "var(--err)" : "";
  if (msg) { $("roll-info").textContent = msg.text; R._geom = { x0: LABEL_W, plotW }; return; }
  $("roll-info").textContent = `${R.cycles} cycles${data && data.errors && data.errors._ ? " · " + data.errors._ : ""}${data && Object.keys(data.errors || {}).filter((k) => k !== "_").length ? " · a pattern failed: " + Object.entries(data.errors).filter(([k]) => k !== "_").map(([k, v]) => k + ": " + v).join("; ") : ""}`;
  R._geom = { x0: LABEL_W, plotW };
}
/* Editing on the roll. A note is a handle on the characters of the code that made it: drag it up or down to change its
   pitch, sideways to move it to another step, press Delete to turn it into a rest, double-click an empty step to put a
   note there. The server works out the new text of the string(s) involved (pytidal/rolledit.py); the page puts it into the
   editor (so Ctrl+Z undoes it) and runs the block again. Where that is not possible, it says why. */
let drag = null;
/* Hearing a note: selecting a note or dragging it to another row plays it once (outside the song), so it can be edited by ear. */
let hearNotes = true, lastAudition = 0;
try { hearNotes = localStorage.getItem("pytidal.hear") !== "0"; } catch (e) { /* no storage: stay on */ }
function audition(n, key, gain) {
  const now = performance.now();
  if (!hearNotes || now - lastAudition < 70) return;
  lastAudition = now;
  const g = Math.round((gain != null ? gain : n.g) * 100) / 100;   // a volume being dragged is heard at its new value
  const body = n.d ? { s: n.s || n.l, gain: g } : { s: n.s || "sine", note: key, gain: g };
  if (n.d && n.s === "gm_drums") body.note = n.k;
  api("/api/audition", body).catch(() => { /* a note that cannot be played is not worth a message */ });
}
R.set = [];                                                       // the notes selected together (Shift+click), when there are several
const sameNote = (a, b) => a.t === b.t && a.a === b.a && a.k === b.k;
function inSet(n) { return R.set.length > 1 && R.set.some((m) => sameNote(m, n)); }
function toggleInSet(n) {                                         // Shift+click: add a note to the selection, or take it out
  if (!R.set.length && R.sel) R.set = [R.sel.note];
  const i = R.set.findIndex((m) => sameNote(m, n));
  if (i >= 0) R.set.splice(i, 1); else { R.set.push(n); audition(n, n.k); }
  R.sel = R.set.length ? { t: n.t, a: n.a, k: n.k, note: R.set[R.set.length - 1] } : null;
  S.selRanges = R.set.flatMap(codeRangesOf);
  rollMessage(R.set.length > 1 ? `${R.set.length} notes selected: drag one up or down to move them all, Delete removes them. Esc unselects.`
                               : R.set.length ? "1 note selected" : "nothing selected", false);
  scheduleHighlight();
}
function rollPoint(e) { const r = rc.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }
function hitRect(e) {
  const p = rollPoint(e);
  for (let i = (R._rects || []).length - 1; i >= 0; i--) { const q = R._rects[i]; if (p.x >= q.x0 && p.x <= q.x1 && p.y >= q.y0 && p.y <= q.y1) return q; }
  return null;
}
function hitNote(e) { const q = hitRect(e); return q ? q.note : null; }
/* the top edge of a note is its volume handle (when the code writes the note's gain as a number) */
function hasGain(n) { return (n.x || []).some((x) => x.f === "gain" && x.i); }
function onTopEdge(e, q) { return rollPoint(e).y - q.y0 <= 4; }
function rollMessage(text, error) { R.msg = { text, error: !!error, until: performance.now() + 7000 }; }
rc.addEventListener("mousemove", (e) => {
  if (drag) return;
  const q = hitRect(e);
  rc.style.cursor = q && hasGain(q.note) && onTopEdge(e, q) ? "ns-resize" : "";
});
rc.addEventListener("mousedown", (e) => {
  if (e.button === 0 && e.shiftKey && !e.ctrlKey) {                // Shift+click on a note: select several
    const h = hitNote(e);
    if (h) { toggleInSet(h); return; }
  }
  const q = e.button === 0 && !e.ctrlKey && !e.shiftKey ? hitRect(e) : null, hit = q ? q.note : null;
  if (hit && hasGain(hit) && onTopEdge(e, q)) {                    // drag the top edge: the note's volume (all selected notes' volumes)
    const several = inSet(hit);
    if (!several) selectNote(hit);
    R._frozenLeft = R.left;
    drag = { kind: "gain", note: hit, y: e.clientY, g0: hit.g, moved: false, several };
    R._drag = { kind: "gain", note: hit, gain: hit.g, moved: false, several };
    return;
  }
  if (hit) {
    if (!inSet(hit)) selectNote(hit);                              // a note of the selection keeps the selection: it is dragged with the others
    R._frozenLeft = R.left;
    drag = { kind: "note", note: hit, x: e.clientX, y: e.clientY, moved: false };
    R._drag = { note: hit, steps: 0, dsemi: 0, moved: false };
    return;
  }
  drag = { kind: "pan", x: e.clientX, left: R.left, moved: false };
});
window.addEventListener("mousemove", (e) => {
  if (!drag) return;
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
  if (drag.kind === "gain") {                                      // 80 pixels up or down is 1.0 of volume
    if (Math.abs(dy) > 2) drag.moved = true;
    R._drag.moved = drag.moved;
    R._drag.gain = Math.min(2, Math.max(0, drag.g0 - dy / 80));
    if (drag.moved && Math.abs(R._drag.gain - (drag.heard != null ? drag.heard : drag.g0)) >= 0.1) {
      drag.heard = R._drag.gain; audition(drag.note, drag.note.k, R._drag.gain);                  // every tenth of volume is heard
    }
    return;
  }
  if (drag.kind === "note") {
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) drag.moved = true;
    const g = R._geom || { plotW: 400 }, rows = R._rows || { rowH: 10 }, n = drag.note, w0 = Math.max(n.b - n.a, 1 / 64);
    R._drag.moved = drag.moved;
    R._drag.steps = Math.round((dx / g.plotW) * R.cycles / w0);
    const dsemi = n.d ? 0 : Math.round(-dy / rows.rowH);
    if (dsemi !== R._drag.dsemi && drag.moved) audition(n, n.k + dsemi);          // hear each row the note passes
    R._drag.dsemi = dsemi;
    return;
  }
  if (Math.abs(dx) > 4) { drag.moved = true; R.follow = false; $("roll-follow").classList.remove("on"); }
  if (drag.moved) { const g = R._geom || { plotW: 400 }; R.left = drag.left - (dx / g.plotW) * R.cycles; }
});
window.addEventListener("mouseup", (e) => {
  if (!drag) return; const d = drag; drag = null;
  if (d.kind === "gain") {
    const change = R._drag; R._drag = null; R._frozenLeft = null;
    if (!d.moved || Math.abs(change.gain - d.g0) < 0.005) return;
    if (d.several) applyRollEdit(R.set.slice(), [{ action: "gain", delta: change.gain - d.g0 }]);   // each by the same amount
    else applyRollEdit(d.note, [{ action: "gain", value: change.gain }]);
    return;
  }
  if (d.kind === "note") {
    const change = R._drag; R._drag = null; R._frozenLeft = null;
    if (!d.moved || (!change.steps && !change.dsemi)) return;
    const several = R.set.length > 1 && inSet(d.note);
    if (several && change.steps) {
      rollMessage("several notes can only be moved up or down together; move one note at a time to change its step", true);
      if (!change.dsemi) return;
    }
    const actions = [];
    if (change.dsemi) actions.push({ action: "pitch", delta: change.dsemi });
    if (change.steps && !several) actions.push({ action: "move", steps: change.steps });
    applyRollEdit(several ? R.set.slice() : d.note, actions);
    return;
  }
  if (d.moved || e.target !== rc) return;
  const r = rc.getBoundingClientRect(), g = R._geom || { x0: LABEL_W, plotW: r.width - LABEL_W };
  const cycle = R.left + ((e.clientX - r.left - g.x0) / g.plotW) * R.cycles;
  if (cycle >= 0) { R.sel = null; S.selRanges = []; scheduleHighlight(); transport("seek", Math.max(0, Math.round(cycle * 16) / 16)); }
});
rc.addEventListener("dblclick", (e) => {                         // an empty step: put a note there
  if (hitNote(e)) return;
  const p = rollPoint(e), g = R._geom, rows = R._rows;
  if (!g || !rows) return;
  const t = R.left + ((p.x - g.x0) / g.plotW) * R.cycles;
  const tracks = (R.data && R.data.tracks) || [], track = S.armed && tracks.includes(S.armed) ? S.armed : tracks[0];
  if (!track) return rollMessage("run some code first: there is no track to add the note to", true);
  let action;
  if (rows.mel && p.y >= rows.top && p.y < rows.top + (rows.hi - rows.lo + 1) * rows.rowH) {
    action = { action: "insert", time: t, key: rows.hi - Math.floor((p.y - rows.top) / rows.rowH), drum: false };
  } else {
    const i = Math.floor((p.y - rows.drumTop) / rows.rowH), row = rows.drums[i];
    if (!row) return;
    action = { action: "insert", time: t, key: row.k, label: row.label, drum: true };
  }
  applyRollEdit(null, [action], track);
});
document.addEventListener("keydown", (e) => {
  if (e.target === ta || e.target.tagName === "INPUT" || e.target.tagName === "SELECT" || !R.sel) return;
  if (e.key === "Delete" || e.key === "Backspace") {
    e.preventDefault(); applyRollEdit(R.set.length > 1 ? R.set.slice() : R.sel.note, [{ action: "delete" }]);
  }
  if (e.key === "Escape") { R.sel = null; R.set = []; S.selRanges = []; scheduleHighlight(); }
});

/* a note on the roll shows its code: purple characters in the editor, and the editor scrolls to them */
function codeRangesOf(note) {
  const cur = ta.value, out = [];
  for (const x of note.x || []) {
    if (!x.i) continue;
    const snap = S.runTexts[x.r]; if (snap == null) continue;
    const starts = lineStarts(snap); if (x.l - 1 >= starts.length) continue;
    const a = mapOffset(snap, cur, starts[x.l - 1] + x.c + x.a), b = mapOffset(snap, cur, starts[x.l - 1] + x.c + x.b);
    if (a != null && b != null && b > a) out.push([a, b]);
  }
  return out;
}
function selectNote(note) {
  audition(note, note.k);
  R.set = [];
  R.sel = { t: note.t, a: note.a, k: note.k, note };
  S.selRanges = codeRangesOf(note);
  if (S.selRanges.length) {
    const line = lineCol(S.selRanges[0][0]).line;
    if (line < Math.round(ta.scrollTop / 20) + 2 || line > Math.round(ta.scrollTop / 20) + Math.floor(ta.clientHeight / 20) - 2) ta.scrollTop = Math.max(0, (line - 6) * 20);
    syncScroll();
    rollMessage(`${note.l}: the code is lit in the editor. Drag to change it, Delete removes it.` +
      (hasGain(note) ? " Drag its top edge for the volume." : ""), false);
  } else {
    rollMessage(`${note.l}: this note is not written as text in the code the page ran, so it cannot be edited here`, false);
  }
  scheduleHighlight();
}
function replaceMinimal(a, b, oldText, newText) {          // only the characters that differ, so the cursor and undo stay tidy
  let p = 0; while (p < oldText.length && p < newText.length && oldText[p] === newText[p]) p++;
  let s = 0; while (s < oldText.length - p && s < newText.length - p && oldText[oldText.length - 1 - s] === newText[newText.length - 1 - s]) s++;
  insertText(newText.slice(p, newText.length - s), a + p, b - s);
}
function blockContaining(offset) {
  const text = ta.value, lines = text.split("\n"), line = lineCol(offset).line - 1;
  let a = line, b = line;
  while (a > 0 && lines[a - 1].trim()) a--;
  while (b < lines.length - 1 && lines[b + 1].trim()) b++;
  return { first: a + 1, code: lines.slice(a, b + 1).join("\n") };
}
async function applyRollEdit(note, actions, trackName) {
  const several = Array.isArray(note);                            // a list of notes: the same edit for all of them
  const one = (n) => ({ k: n.k, a: n.a, b: n.b, t: n.t, g: n.g, x: n.x || [] });
  const first = several ? note[0] : note;
  const track = trackName || (first && R.data ? R.data.tracks[first.t] : null);
  try {
    const plan = await api("/api/roll_edit", { track, ...(several ? { notes: note.map(one) } : { note: first ? one(first) : {} }), actions });
    if (!plan.edits.length) { rollMessage(plan.message, false); return; }
    const cur = ta.value, items = [];
    for (const ed of plan.edits) {
      const snap = S.runTexts[ed.run];
      if (snap == null) throw new Error("that part of the code was run before this page could see it: run it again, then edit");
      const off = lineStarts(snap)[ed.line - 1] + ed.col;
      const a = mapOffset(snap, cur, off), b = mapOffset(snap, cur, off + ed.old.length);
      if (a == null || b == null || cur.slice(a, b) !== ed.old) throw new Error("the code changed here since it was run: run it again, then edit");
      items.push({ a, b, ed });
    }
    items.sort((x, y) => y.a - x.a);
    suppressAc = true;                                          // an edit from the roll is no typing: no completion popup
    try { for (const it of items) replaceMinimal(it.a, it.b, it.ed.old, it.ed.new); } finally { suppressAc = false; }
    closeAc();
    R.sel = null; R.set = []; S.selRanges = [];
    rollMessage(plan.message + " ✓", false); log("piano roll: " + plan.message, "ok");
    const blocks = new Map();                                   // every block that was touched, once
    for (const it of items) { const b = blockContaining(it.a); blocks.set(b.first, b); }
    // a block that only defines a variable (chords = note(...)) changes nothing that is playing until the code that
    // uses it runs again, so then the whole file is run; blocks with their own track (d1(...)) are enough
    if ([...blocks.values()].every((b) => /(^|[^\w.])d\d+\s*\(/m.test(b.code))) { for (const b of blocks.values()) await run(b.code, "block", b.first); }
    else await run(ta.value, "all", 1);
    await refreshRoll();                                       // the notes now point at the new run, not the old text
  } catch (e) {
    const stale = /changed here since it was run/.test(e.message);
    if (stale) { await refreshRoll(); e.message = "the roll was showing an older run; it is up to date now, so try again"; }
    rollMessage(e.message, true); log("piano roll: " + e.message, "error");
  }
}
async function refreshRoll() {                                   // fetch the roll now, whatever the throttle says
  for (let i = 0; i < 40 && R.fetching; i++) await new Promise((r) => setTimeout(r, 50));
  R.lastFetch = 0; await fetchRoll(true);
}
rc.addEventListener("wheel", (e) => {
  e.preventDefault();
  if (e.ctrlKey || e.metaKey) { zoomRoll(e.deltaY > 0 ? 1.25 : 0.8); }
  else { R.follow = false; $("roll-follow").classList.remove("on"); R.left += (e.deltaY + e.deltaX) / 120 * (R.cycles / 8); }
}, { passive: false });
function zoomRoll(f) { R.cycles = Math.min(64, Math.max(1, Math.round(R.cycles * f * 4) / 4)); R.data = null; }
$("roll-zoom-in").onclick = () => zoomRoll(0.8);
$("roll-zoom-out").onclick = () => zoomRoll(1.25);
$("roll-hear").classList.toggle("on", hearNotes);
$("roll-hear").onclick = () => {
  hearNotes = !hearNotes; $("roll-hear").classList.toggle("on", hearNotes);
  try { localStorage.setItem("pytidal.hear", hearNotes ? "1" : "0"); } catch (e) { /* ok */ }
};
$("roll-follow").onclick = () => { R.follow = !R.follow; $("roll-follow").classList.toggle("on", R.follow); };

/* ----------------------------------------------------------------------------------------------- meters, scope */
function drawMeters() {
  const a = S.audio;
  const key = a ? a : null, size = innerWidth + "x" + innerHeight + "|" + cssStamp;
  if (meterKey && meterKey[0] === key && meterKey[1] === size) return;
  meterKey = [key, size]; S.draws.meters++;
  const css = cssv();
  let o = fitCanvas($("meter")), ctx = o.ctx;
  ctx.clearRect(0, 0, o.w, o.h);
  const peak = a ? Math.min(1, a.peak) : 0, hgt = o.h * peak;
  ctx.fillStyle = peak > 0.95 ? css.getPropertyValue("--err") : peak > 0.7 ? css.getPropertyValue("--warn") : css.getPropertyValue("--ok");
  ctx.fillRect(2, o.h - hgt, o.w - 4, hgt);
  o = fitCanvas($("scope")); ctx = o.ctx; ctx.clearRect(0, 0, o.w, o.h);
  ctx.strokeStyle = css.getPropertyValue("--accent"); ctx.lineWidth = 1; ctx.beginPath();
  const sc = a && a.scope && a.scope.length ? a.scope : [0, 0];
  sc.forEach((v, i) => { const px = (i / (sc.length - 1)) * o.w, py = o.h / 2 - Math.max(-1, Math.min(1, v * 2)) * (o.h / 2 - 2); i ? ctx.lineTo(px, py) : ctx.moveTo(px, py); });
  ctx.stroke();
  o = fitCanvas($("spectrum")); ctx = o.ctx; ctx.clearRect(0, 0, o.w, o.h);
  const sp = a && a.spectrum ? a.spectrum : [];
  const bw = o.w / Math.max(sp.length, 1);
  ctx.fillStyle = css.getPropertyValue("--meth");
  sp.forEach((v, i) => { const hh = v * (o.h - 2); ctx.fillRect(i * bw + 1, o.h - hh, Math.max(bw - 2, 1), hh); });
}

/* ---------------------------------------------------------------------------------------------------- main loop */
function frame() {
  S.draws.frames++;
  drawTimeline(); drawRoll(); drawMeters();
  requestAnimationFrame(frame);
}
function connect() {
  const es = new EventSource("/api/events?t=" + encodeURIComponent(TOKEN));
  es.addEventListener("tick", (e) => {
    const d = JSON.parse(e.data);
    const audio = JSON.stringify(d.audio);                     // the same numbers as last time (silence): keep the old object, so the meters skip
    if (audio !== S.audioJson) { S.audio = d.audio; S.audioJson = audio; } S.activeRaw = d.active || [];
    applyState(d); updatePlaying(false); updateTrackMeters(d.levels); $("conn").classList.add("up");
  });
  es.onerror = () => { $("conn").classList.remove("up"); };
}

/* -------------------------------------------------------------------------------------------------------- start */
const STARTER = `# pytidal: Ctrl+Enter runs the block under the cursor, Ctrl+Shift+Enter runs everything.
setcps(0.5)

d1(s("bd*2 [~ bd] bd, ~ sn").gain(0.8))

d2(s("hh*8").gain(0.4).pan(sine))

d3(note("c2 [~ c2] eb2 g1").s("saw").cutoff(500).gain(0.6))
`;
async function start() {
  setTab("help"); renderProblems(); renderHelpList("");
  try {
    const f = await api("/api/file");
    ta.value = f.text || STARTER; if (f.path) $("filename").textContent = f.path;
    if (f.run_id) S.runTexts[f.run_id] = f.ran_text;          // the file pytidal ran when it started
  } catch (e) { ta.value = STARTER; }
  try { applyState(await api("/api/state")); } catch (e) { /* ok */ }
  try { indexSymbols(await api("/api/symbols")); renderHelpList(""); } catch (e) { log("could not load help: " + e.message, "error"); }
  scheduleHighlight(); runLint(); updateStatus();
  connect(); frame();
  checkSetup();
  ta.focus();
}
window.addEventListener("beforeunload", (e) => { if (S.dirty) { e.preventDefault(); e.returnValue = ""; } });
document.addEventListener("keydown", (e) => {
  if (e.target === ta || e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
  if (e.key === " " && !e.ctrlKey) { e.preventDefault(); $("btn-play").click(); }
});
window.PYTIDAL_DEBUG = { S, analyze, completions, tokenize, currentBlock, caretPixel };
window.pytidalUnsaved = () => S.dirty;   // the desktop app asks before closing while this is true
start();
})();
