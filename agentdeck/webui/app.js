"use strict";
const $ = id => document.getElementById(id);
const make = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const desk = matchMedia("(pointer: fine)").matches;
const TAGS = {claude: "C", opencode: "O", copilot: "P", cursor: "U", codex: "X", perplexity: "L", m365: "M", shell: "$", edit: "V"};
const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } };

let deck = {windows: [], agents: [], panel: ""}, agent = "", pick = "claude";
let pane = "", es = null, heard = 0, meta = null, wantFit = false, wasFit = false;
let guest = "";                                                 // came by the link of a shared session: its name for the server
let writes = true;                                              // may type: everybody but a guest who can only watch
let size = +store("size") || 13, zoom = +store("zoom") || 1, cw = 0, lh = 0, font = 0, full = {};

// ------------------------------------------------------------------ server

async function api(path, body) {
  const r = await fetch("/api/" + path, body === undefined ? {} :
    {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const d = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== "login" && !guest) { signIn(); throw new Error("sign in"); }
  if (!r.ok) throw Object.assign(new Error(d.error || "error " + r.status), {status: r.status});
  return d;
}

let toastTimer;
function toast(text, good) {
  $("toast").classList.toggle("good", !!good);
  $("toast").textContent = text; $("toast").hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => $("toast").hidden = true, 4000);
}
const oops = e => toast(e instanceof TypeError ? "No connection to the deck" : e.message);

function signIn() { leave(); $("app").hidden = true; $("login").hidden = false; }
async function useToken(t) {
  try { await api("login", {token: t}); $("login").hidden = true; await begin(); }
  catch (e) { signIn(); oops(e); }
}
const tokenIn = s => (s.match(/[#&]t=([\w-]+)/) || [0, s.trim()])[1];
$("login").onsubmit = e => {
  e.preventDefault();
  const v = $("token").value, s = v.match(/#s=[\w-]+/);
  if (s) location.hash = s[0]; else useToken(tokenIn(v));       // (the link of a shared session loads the page anew)
};

// ------------------------------------------------------------------ the list

function row(a, title, right, sub, act) {
  const b = make("button", "item");
  b.append(make("span", "tag " + a, TAGS[a] || "?"), make("b", "", title), right, make("small", "", sub));
  b.onclick = act;
  return b;
}
function ago(s) {
  for (const [u, n] of [["y", 31536000], ["mo", 2592000], ["d", 86400], ["h", 3600], ["m", 60]]) if (s >= n) return Math.floor(s / n) + u;
  return "now";
}
// Only what differs is drawn again: a row that is replaced under a finger loses the tap.
function fill(box, what, draw) {
  what = JSON.stringify([what, pane]);
  if (box.drawn !== what) { box.drawn = what; box.replaceChildren(...draw()); }
}
const working = w => w.quiet >= 0 && w.quiet < 6;
const stateOf = w => working(w) ? "working" : w.quiet < 60 ? "open" : "quiet " + ago(w.quiet);
const pill = w => make("i", "state" + (working(w) ? " busy" : ""), stateOf(w));
let openKeys = null;
async function loadState() {
  deck = await api("state");
  $("host").textContent = deck.host;
  fill($("windows"), [deck.windows.map(w => ({...w, quiet: stateOf(w)})), deck.panel], drawWindows);
  drawSessions();
  const keys = deck.windows.map(w => w.key).sort().join(), changed = openKeys !== null && openKeys !== keys;
  openKeys = keys;
  if (changed) loadSessions().catch(() => {});                  // they are listed first
}
function drawWindows() {
  const out = deck.windows.map(w => {
    const right = pill(w);
    const where = {remote: "sized for a browser", hidden: "hidden on the desk"}[w.where];
    const r = row(w.agent, w.label.replace(/^\w+: /, ""), right, `${w.slot} · ${w.cwd || w.agent}${where ? " · " + where : ""}${w.shared ? " · " + w.shared : ""}`, () => go(w.id));
    r.classList.add("active"); r.classList.toggle("now", w.id === pane);
    return r;
  });
  if (!out.length) out.push(make("div", "empty", "Nothing is running."));
  if (deck.panel) {
    const r = row("panel", "Left panel", make("i"), "the deck's own list, with all its keys", () => go(deck.panel));
    r.firstChild.textContent = "≡"; r.classList.toggle("now", deck.panel === pane); out.push(r);
  }
  return out;
}
let asked = 0, found = null;
async function loadSessions() {
  const n = ++asked;
  const d = await api("sessions?" + new URLSearchParams({q: $("search").value.trim(), agent}));
  if (n !== asked) return;
  $("total").textContent = d.total;
  found = d; drawSessions();
  $("folders").replaceChildren(...d.folders.map(f => { const o = make("option"); o.value = f; return o; }));
}
function drawSessions() {                                       // a session that has a window stands out, and says what it does
  if (!found) return;
  const d = found, now = Date.now() / 1000, win = new Map(deck.windows.map(w => [w.key, w]));
  const right = s => win.has(s.key) ? stateOf(win.get(s.key)) : ago(now - s.updated);
  fill($("sessions"), [d.total, agent, d.sessions.map(s => [s, right(s), win.has(s.key) && win.get(s.key).slot])], () => {
    const out = d.sessions.map(s => {
      const w = win.get(s.key), folder = s.cwd + (s.folder ? " ▸ " + s.folder : "");
      const r = row(s.agent, (s.star ? "★ " : "") + s.title, w ? pill(w) : make("i", "", right(s)), (w ? `window ${w.slot} · ` : "") + folder, async e => {
        const b = e.currentTarget; b.disabled = true;
        try { go((await api("open", {key: s.key})).pane); } catch (x) { oops(x); }
        b.disabled = false;
      });
      if (w) { r.classList.add("active"); r.classList.toggle("now", w.id === pane); }
      return r;
    });
    if (!d.sessions.length) out.push(make("div", "empty", agent === "open" ? "No session has a window." : "No sessions match."));
    else if (d.total > d.sessions.length) out.push(make("div", "empty", `${d.total - d.sessions.length} more: search to find them.`));
    return out;
  });
}
function chips(box, all, chosen, act) {
  box.replaceChildren(...all.map(([id, name]) => {
    const b = make("button", id, name); b.type = "button"; b.setAttribute("aria-pressed", id === chosen); b.onclick = () => act(id); return b;
  }));
}
function drawFilter() {
  chips($("filter"), [["", "All"], ["open", "Active"], ...deck.agents.map(a => [a.id, a.name])], agent, id => { agent = id; drawFilter(); loadSessions().catch(oops); });
}
let typing;
$("search").oninput = () => { clearTimeout(typing); typing = setTimeout(() => loadSessions().catch(oops), 200); };

function drawAgents() {
  const all = [...deck.agents.map(a => [a.id, a.name]), ["shell", "Shell"]];
  if (!all.some(a => a[0] === pick)) pick = all[0][0];
  chips($("agents"), all, pick, id => { pick = id; drawAgents(); });
}
$("new").onclick = () => { drawAgents(); $("newbox").returnValue = ""; $("newbox").showModal(); };
$("newbox").onclose = async () => {
  if ($("newbox").returnValue !== "ok") return;
  try { go((await api("new", {agent: pick, cwd: $("cwd").value})).pane); } catch (e) { oops(e); }
};

// ------------------------------------------------------------------ one window

const wide = matchMedia("(min-width: 900px)");
function go(id) { location.hash === "#w" + id.slice(1) ? route() : location.hash = "w" + id.slice(1); }
function route() {
  const m = location.hash.match(/^#w(\d+)$/);
  if (m && "%" + m[1] !== pane) watch("%" + m[1]);
  if (!m) leave();
  refresh();
}
addEventListener("hashchange", () => { if (guest || /^#[st]=/.test(location.hash)) location.reload(); else route(); });
$("back").onclick = () => { location.hash = ""; };

function leave() {
  if (es) es.close();
  if (hearing) hush();
  es = null; pane = ""; meta = null; wantFit = wasFit = false;
  $("app").classList.remove("open"); $("menu").hidden = true; document.activeElement.blur();
}
function watch(id) {
  leave(); pane = id; $("app").classList.add("open"); $("label").textContent = "";
  $("rows").replaceChildren(); $("cursor").hidden = true;
  setLive(desk || id === deck.panel); connect();
}
function connect() {
  if (es) es.close();
  heard = Date.now();
  const me = es = new EventSource("/api/stream?" + (guest ? "share=" + guest : "pane=" + encodeURIComponent(pane)));
  me.onmessage = e => { if (me === es) { alive(); show(JSON.parse(e.data)); } };
  me.addEventListener("ping", () => { if (me === es) alive(); });
  me.addEventListener("out", () => { if (me === es) { es.close(); es = null; guest ? look() : loadState().catch(oops); } });
  me.addEventListener("gone", () => { if (me === es && guest) { es.close(); es = null; look(); } else if (me === es) { toast("That window was closed"); location.hash = ""; leave(); } });
  me.onerror = async () => {
    if (me !== es) return;
    $("offline").hidden = false;
    if (me.readyState !== EventSource.CLOSED) return;           // it tries again by itself
    if (guest) { es = null; clearTimeout(looking); looking = setTimeout(look, 2000); return; }
    try { if (!(await api("state")).windows.concat({id: deck.panel}).some(w => w.id === pane)) { location.hash = ""; return leave(); } } catch (e) { /* still offline */ }
    setTimeout(() => { if (me === es) connect(); }, 2000);
  };
}
function alive() { heard = Date.now(); $("offline").hidden = true; }

const css = c => typeof c === "string" ? c : c < 16 ?
  ["#3b3e45", "#f0675c", "#7ec96f", "#e5b84b", "#6c9ef8", "#cf86e8", "#4fc4cf", "#cfd2d8", "#7a7f8a", "#ff8a80", "#a5e08f", "#ffd76e", "#94baff", "#e3a8f7", "#7fe0e8", "#ffffff"][c] :
  c > 231 ? `rgb(${Array(3).fill((c - 232) * 10 + 8)})` :
  `rgb(${[Math.floor((c - 16) / 36), Math.floor((c - 16) / 6) % 6, (c - 16) % 6].map(v => v ? v * 40 + 55 : 0)})`;
function drawRow(runs) {
  const d = make("div", runs.length ? "" : "blank");
  for (const [text, cells, fg, bg, fl = 0] of runs) {
    if (!cells && fg == null && bg == null && !fl) { d.append(text); continue; }
    const s = make(cells ? "s" : "span", "", text), st = s.style;
    let f = fg == null ? "" : css(fl & 1 && fg < 8 ? fg + 8 : fg), b = bg == null ? "" : css(bg);
    if (fl & 16) [f, b] = [b || "#0c0d0f", f || "#e4e5e8"];
    if (f) st.color = f;
    if (b) st.backgroundColor = b;
    if (cells) st.width = cells + "ch";                         // whatever the font makes of it
    if (fl & 1) st.fontWeight = "bold";
    if (fl & 2) st.opacity = .6;
    if (fl & 4) st.fontStyle = "italic";
    if (fl & 40) st.textDecoration = (fl & 8 ? "underline " : "") + (fl & 32 ? "line-through" : "");
    d.append(s);
  }
  return d;
}
const term = $("term");
const atEnd = () => !(meta && meta.panel) && term.scrollHeight - term.scrollTop - term.clientHeight < 40;

function show(msg) {
  const end = msg.meta.panel ? false : msg.reset || atEnd(), rows = $("rows"), old = meta;
  meta = msg.meta;
  if (!meta.open && !wasFit) { location.hash = ""; return leave(); }      // it ended: the deck shows an empty window
  if (!old || old.cols !== meta.cols || old.fit !== meta.fit) measure();
  if (msg.add) {
    const add = msg.add.map(drawRow);
    if (msg.reset) rows.replaceChildren(...add);
    else {
      for (let i = 0; i < msg.cut; i++) rows.children[msg.at].remove();
      rows.children[msg.at] ? rows.children[msg.at].before(...add) : rows.append(...add);
    }
  }
  $("label").textContent = (meta.slot ? meta.slot + " " : "") + meta.label;
  $("fit").hidden = !meta.slot; $("more").hidden = false;
  for (const b of $("menu").querySelectorAll("[data-do=hide],[data-do=show],[data-do=close]"))
    b.hidden = !meta.slot || b.dataset.do === "hide" && meta.hidden && !meta.fit || b.dataset.do === "show" && !meta.hidden;
  if (msg.reset && wantFit && !meta.fit && msg.lapsed) fit(true);         // back from a locked phone
  else if (wasFit && !meta.fit) wantFit = false;                          // somebody took it back at the desk
  wasFit = meta.fit;
  $("fit").setAttribute("aria-pressed", meta.fit);
  placeCursor();
  if (meta.panel) {                                             // its list is at the top, what it asks for at the bottom
    const asks = /_\s*$/.test(rows.lastChild ? rows.lastChild.textContent : "");
    rows.classList.add("panel");
    if (msg.reset || asks !== asking) term.scrollTop = asks ? term.scrollHeight : 0;
    asking = asks;
  } else rows.classList.remove("panel");
  if (end) term.scrollTop = term.scrollHeight;
}
let asking = false;
function placeCursor() {
  const c = $("cursor");
  c.hidden = !meta || !meta.cur[2];
  if (c.hidden) return;
  Object.assign(c.style, {left: 4 + meta.cur[1] * cw + "px", top: 4 + meta.cur[0] * lh + "px", width: cw + "px", height: lh + "px"});
}
function charWidth(px) {
  const s = make("span", "", "0".repeat(100)); s.style.position = "absolute"; s.style.visibility = "hidden"; s.style.fontSize = px + "px";
  term.append(s); const w = s.getBoundingClientRect().width / 100; s.remove(); return w;
}
function measure() {                                            // a fitted window has our text size; another one is made to fit
  if (!meta) return;
  const per = charWidth(100) / 100, room = term.clientWidth - 8;
  font = meta.fit ? size : Math.max(6, Math.min(16, room / (meta.cols * per))) * zoom;
  const end = atEnd();
  term.style.fontSize = font + "px"; cw = charWidth(font); lh = Math.round(font * 1.25);
  term.style.lineHeight = lh + "px";
  let sheet = document.adoptedStyleSheets && document.adoptedStyleSheets[0];
  if (document.adoptedStyleSheets) {
    if (!sheet) { sheet = new CSSStyleSheet(); document.adoptedStyleSheets = [sheet]; }
    sheet.replaceSync(`#rows div, #rows s, #rows span { height: ${lh}px }`);
  }
  placeCursor();
  if (end) term.scrollTop = term.scrollHeight;
}

async function fit(on) {
  wantFit = on;
  try {
    const w = charWidth(size), l = Math.round(size * 1.25), h = Math.max(term.clientHeight, full[term.clientWidth] || 0);
    await api("fit", {pane, on, cols: Math.floor((term.clientWidth - 8) / w), rows: Math.floor((h - 8) / l)});
  } catch (e) { wantFit = false; oops(e); }
}
$("fit").onclick = () => fit(!(meta && meta.fit));
let refit, lastWidth = 0;
new ResizeObserver(() => {
  if (!meta) return;
  full[term.clientWidth] = Math.max(full[term.clientWidth] || 0, term.clientHeight);     // the height without the keyboard
  const end = lastEnd;
  measure();
  if (end) term.scrollTop = term.scrollHeight;
  if (meta.fit && lastWidth && lastWidth !== term.clientWidth) { clearTimeout(refit); refit = setTimeout(() => meta && meta.fit && fit(true), 300); }
  lastWidth = term.clientWidth;
}).observe(term);
let lastEnd = true;
term.addEventListener("scroll", () => { lastEnd = atEnd(); $("down").hidden = lastEnd || !meta || meta.panel; });
$("down").onclick = () => { term.scrollTop = term.scrollHeight; };

$("more").onclick = e => { e.stopPropagation(); $("menu").hidden = !$("menu").hidden; };
document.addEventListener("click", () => { $("menu").hidden = true; });
$("menu").onclick = async e => {
  const act = e.target.dataset.do;
  if (act === "bigger" || act === "smaller") {
    e.stopPropagation();
    const f = act === "bigger" ? 1 : -1;
    if (meta && meta.fit) { store("size", size = Math.max(8, Math.min(24, size + f))); measure(); fit(true); }
    else { store("zoom", zoom = Math.max(.5, Math.min(4, zoom * (f > 0 ? 1.15 : 1 / 1.15)))); measure(); }
  } else if (act && (act !== "close" || confirm("Close this window? What runs in it is stopped; the session stays in the list."))) {
    try { await api(act, {pane}); if (act === "close") { location.hash = ""; } } catch (x) { oops(x); }
  }
};

// ------------------------------------------------------------------ a shared session

let link = "", can = true;                                      // can: be opened from here
async function beGuest(token) {                                 // this opens the session, if it has no window
  link = token; $("reopen").disabled = true;
  document.body.classList.add("guest", "watcher"); writes = false;
  $("login").hidden = true; $("app").hidden = false; $("app").classList.add("open"); $("watching").hidden = false;
  try { const d = await api("login", {share: token}); guest = d.share; can = d.can; await look(); }
  catch (e) {
    wait(e.status === 401 ? "This link does not work any more. Ask for a new one." : "No connection to the deck.");
    if (e.status !== 401) setTimeout(() => beGuest(token), 4000);
  }
  $("reopen").disabled = false;
}
$("reopen").onclick = () => beGuest(link);
function wait(why, button) {
  pane = ""; meta = null; $("waiting").firstChild.textContent = why; $("waiting").hidden = false; $("reopen").hidden = !button;
  for (const id of ["term", "more", "offline", "down", "menu"]) $(id).hidden = true;
}
let looking;
async function look() {                                         // until the session has a window
  clearTimeout(looking);
  try {
    const d = await api("shared?share=" + guest);
    deck.ca = d.ca; $("label").textContent = d.label; document.title = d.label + " · AgentDeck";
    $("watching").textContent = d.write ? "you can type" : "watching";
    document.body.classList.toggle("writer", d.write);
    document.body.classList.toggle("watcher", !d.write || !d.open);       // no window: nothing to type into
    if (writes !== d.write) { writes = d.write; setLive(writes && desk); } else grow();
    if (d.open) { $("waiting").hidden = true; $("term").hidden = false; pane = "shared"; return connect(); }
    wait(can ? "This session was closed." : "This session is not open, and can only be opened on the deck. Then it shows here.", can);
  } catch (e) {
    document.body.classList.add("watcher");
    wait(e.status === 401 ? "This session is no longer shared." : "No connection to the deck. Trying again…");
    if (e.status === 401) { $("watching").hidden = true; return; }
  }
  looking = setTimeout(look, 3000);
}

// ------------------------------------------------------------------ typing

let queue = [], sending = false;
function send(...items) {                                       // one request at a time, so that keys stay in order
  if (!pane || !writes) return;
  for (const it of items) {
    const last = queue[queue.length - 1];
    if (last && last.pane === pane && it.text && last.text && !it.whole && !last.whole) last.text += it.text;
    else queue.push({...it, pane});
  }
  if (!sending) flush();
}
async function flush() {
  sending = true;
  while (queue.length) {
    const to = queue[0].pane, n = queue.findIndex(i => i.pane !== to), items = queue.splice(0, n < 0 ? queue.length : n);
    try { await api(guest ? "type?share=" + guest : "type", {pane: to, items}); }
    catch (e) {
      queue = []; oops(e);
      const lost = items.filter(i => i.whole).map(i => i.text).join("\n");       // a message is not lost with the connection
      if (lost && !$("text").value) { $("text").value = lost; grow(); }
    }
  }
  sending = false;
}
const text = $("text");
let live = false, ctrl = false, shift = false, before = "";
function setLive(on) {
  if (on && hearing) hush();
  live = on; $("live").setAttribute("aria-pressed", on); $("view").classList.toggle("live", on);
  text.value = before = ""; text.placeholder = on ? "Every key goes straight to the window" : "Message or command"; $("send").hidden = on; grow();
}
function setCtrl(on) { ctrl = on; $("ctrl").setAttribute("aria-pressed", on); }
function setShift(on) { shift = on; $("shift").setAttribute("aria-pressed", on); }
// The key of a button, with Ctrl and Shift if they were tapped before it; they count for one key.
function withMods(k) {
  const c = ctrl, s = shift;
  setCtrl(false); setShift(false);
  if (k === "Tab" && s) return "BTab";
  if (/-|^(Space|BSpace|BTab|Escape)$/.test(k)) return k === "Space" && c ? "C-Space" : k;
  return (c ? "C-" : "") + (s ? "S-" : "") + k;
}
function grow() {
  text.style.height = "auto";
  if (text.scrollHeight) text.style.height = text.scrollHeight + 2 + "px";      // (0: it is not on the screen)
}
$("live").onclick = () => { setLive(!live); text.focus(); };
$("ctrl").onclick = () => setCtrl(!ctrl);
$("shift").onclick = () => setShift(!shift);

// Phone keyboards tell what the field holds, not which keys were pressed: what changed is what was typed.
const waits = /^(zh|ja|ko)/.test(navigator.language);           // there half-typed words are not text yet
function typed(e) {
  let v = text.value;
  if (shift && v.length === before.length + 1 && v.startsWith(before) && !e.isComposing) {
    text.value = v = before + v.slice(-1).toUpperCase(); setShift(false);
  }
  if (ctrl && v.length === before.length + 1 && /[a-z]/i.test(e.data || "")) {
    send({key: "C-" + e.data.toLowerCase()}); setCtrl(false); text.value = before; return;
  }
  if (!live) { if (hearing) { hearing.base = v; hearing.skip = true; hearing.rec.abort(); } before = v; return grow(); }
  if (e.isComposing && waits) return;
  let a = 0;
  while (a < v.length && a < before.length && v[a] === before[a]) a++;
  for (let i = [...before.slice(a)].length; i > 0; i--) send({key: "BSpace"});
  v.slice(a).split("\n").forEach((part, i) => { if (i) send({key: "Enter"}); if (part) send({text: part}); });
  before = v;
  if (v.includes("\n") || v.length > 200 && !e.isComposing) text.value = before = "";
}
text.addEventListener("input", typed);
text.addEventListener("compositionend", e => { if (live && waits) typed({data: e.data}); });
$("say").onsubmit = e => {
  e.preventDefault();
  const v = text.value;
  send(...(v ? [{text: v, whole: true}] : []), {key: "Enter"});
  text.value = before = ""; grow(); term.scrollTop = term.scrollHeight;
  if (hearing) { hearing.base = ""; hearing.skip = true; hearing.rec.abort(); }      // go on listening, with an empty field
};
const NAMED = {ArrowUp: "Up", ArrowDown: "Down", ArrowLeft: "Left", ArrowRight: "Right", Escape: "Escape", Tab: "Tab", Home: "Home", End: "End",
  PageUp: "PPage", PageDown: "NPage", Delete: "DC", Backspace: "BSpace", Enter: "Enter"};
text.addEventListener("keydown", e => {
  if (e.isComposing || e.keyCode === 229) return;
  if (!live) {
    if (e.key === "Enter" && desk && !e.shiftKey) { e.preventDefault(); $("say").requestSubmit(); }
    return;
  }
  let k = NAMED[e.key] || (/^F\d+$/.test(e.key) ? e.key : "");
  if (k === "BSpace" && text.value && !e.ctrlKey && !e.altKey) return;      // the field changes, and that is sent
  if (k === "Tab" && e.shiftKey) k = "BTab";
  else if (k && (e.shiftKey || e.ctrlKey || e.altKey)) k = (e.ctrlKey ? "C-" : "") + (e.altKey ? "M-" : "") + (e.shiftKey ? "S-" : "") + k;
  k = k.replace(/^C-M-S-/, "C-M-");
  if (!k && /^[a-z0-9]$/i.test(e.key) && (e.ctrlKey || e.altKey) && !e.metaKey && !e.getModifierState("AltGraph")) {
    if (e.ctrlKey && /^[cv]$/i.test(e.key) && (e.key.toLowerCase() === "v" || getSelection().toString())) return;   // copy, paste
    k = (e.ctrlKey ? "C-" : "") + (e.altKey ? "M-" : "") + e.key.toLowerCase();
  }
  if (!k || e.metaKey) return;
  e.preventDefault(); send({key: k}); text.value = before = "";
});

// ------------------------------------------------------------------ voice

// The browser's own speech recognition. What is heard goes into the field, to be read before it is sent.
const LANGS = {zh: ["中", "zh-CN", "中文"], sv: ["SV", "sv-SE", "Svenska"], en: ["EN", "en-US", "English"]};
const mine = navigator.language.slice(0, 2);
let lang = LANGS[store("lang")] ? store("lang") : LANGS[mine] ? mine : "en";
let hearing = null;                                             // {rec, base: the text before this phrase, heard, skip, error}
const langCode = () => (navigator.languages || []).find(l => l.startsWith(lang + "-") && /^[a-z]{2}-[A-Z]{2}$/.test(l)) || LANGS[lang][1];
function setLang(l) { store("lang", lang = l); $("lang").textContent = LANGS[l][0]; $("lang").title = LANGS[l][2]; }
setLang(lang);
$("lang").onclick = () => {
  const all = Object.keys(LANGS);
  setLang(all[(all.indexOf(lang) + 1) % all.length]); toast(LANGS[lang][2], true);
  if (hearing) hearing.rec.stop();                              // the next phrase is heard in the new language
};
const CJK = /[\u3000-\u9fff\uff00-\uffef]/;
function join(a, b) {
  b = b.trim();
  return !a || !b || /\s$/.test(a) || CJK.test(a.slice(-1)) || CJK.test(b[0]) || /^[.,!?;:]/.test(b) ? a + b : a + " " + b;
}
function noVoice(why) {
  $("why").textContent = why; $("how").hidden = location.protocol !== "https:" || deck.ca === false;
  if (!$("voicebox").open) $("voicebox").showModal();
}
const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
function listen() {
  if (!isSecureContext) return noVoice("Browsers give the microphone only to https pages, and this one came over plain http.");
  if (!Rec) return noVoice("This browser has no speech recognition of its own; Safari and Chrome have.");
  if (live) setLive(false);
  hearing = {rec: null, base: text.value, heard: false, skip: false, error: ""};
  $("mic").setAttribute("aria-pressed", true); $("view").classList.add("speaking");
  phrase();
}
function phrase() {                                             // one after the other: phones do not manage "continuous" well
  const me = hearing, rec = me.rec = new Rec(), code = langCode();
  rec.lang = code; rec.interimResults = true; rec.continuous = false; rec.maxAlternatives = 1;
  me.heard = me.skip = false; me.error = "";
  rec.onresult = e => {
    if (hearing !== me || me.rec !== rec || me.skip) return;
    me.heard = true;
    text.value = before = join(me.base, [...e.results].map(r => r[0].transcript).reduce(join, ""));
    grow(); text.scrollTop = text.scrollHeight;
  };
  rec.onerror = e => {
    if (hearing !== me || me.rec !== rec) return;
    if (e.error === "aborted" || e.error === "no-speech") return;
    me.error = e.error;
    if (e.error === "not-allowed") noVoice("The browser was not allowed to use the microphone. Allow it for this page in the browser's settings, then try again.");
    else if (e.error === "service-not-allowed") noVoice("The phone does not let this page use speech recognition. On an iPhone that is so when the page was opened from the Home Screen: open it in Safari. Siri or Dictation has to be on, too.");
    else toast({"language-not-supported": "Speech recognition does not know " + LANGS[lang][2] + " here", network: "Speech recognition has no connection",
      "audio-capture": "No microphone found"}[e.error] || "Speech recognition: " + e.error);
  };
  rec.onend = () => {
    if (hearing !== me || me.rec !== rec) return;
    if (me.error || !(me.heard || me.skip || code !== langCode())) return hush();      // silence: nobody speaks any more
    me.base = text.value; phrase();
  };
  try { rec.start(); } catch (x) { hush(); toast("The microphone did not start"); }
}
function hush() {
  const me = hearing; hearing = null;
  $("mic").setAttribute("aria-pressed", false); $("view").classList.remove("speaking");
  if (me && me.rec) try { me.rec.abort(); } catch (x) { /* it was over */ }
}
$("mic").onclick = () => hearing ? hush() : listen();
document.addEventListener("visibilitychange", () => { if (document.hidden && hearing) hush(); });

// The buttons keep the phone's keyboard up (no focus change), and some repeat while held.
let held;
const letGo = () => { clearTimeout(held); clearInterval(held); };
$("keys").addEventListener("mousedown", e => e.preventDefault());
$("keys").addEventListener("pointerdown", e => {
  const b = e.target.closest("[data-key]");
  if (!b) return;
  const key = withMods(b.dataset.key), one = () => send({key});
  one(); letGo();
  if (live && b.dataset.key === "Enter") text.value = before = "";
  if ("repeat" in b.dataset) held = setTimeout(() => { held = setInterval(one, 90); }, 400);
});
$("keys").addEventListener("click", e => {                      // from a keyboard or a screen reader: no pointer came first
  const b = e.target.closest("[data-key]");
  if (b && e.detail === 0) send({key: withMods(b.dataset.key)});
});
for (const ev of ["pointerup", "pointercancel", "pointerleave"]) $("keys").addEventListener(ev, letGo);

// Swipes and taps. A program that fills the screen has no scrollback here: it gets the wheel instead.
function cellAt(x, y) {
  const rows = $("rows"), r = rows.getBoundingClientRect(), hit = document.elementFromPoint(x, y), div = hit && hit.closest("#rows > div");
  const n = div ? [...rows.children].indexOf(div) : Math.floor((y - r.top) / lh);
  return {x: Math.max(0, Math.min(meta.cols - 1, Math.floor((x - r.left) / cw))), y: Math.max(0, Math.min(meta.rows - 1, n - (meta.cur[0] - meta.cy)))};
}
function wheel(up, n, x, y) {
  if (meta.mouse) send({mouse: up ? 64 : 65, n, ...cellAt(x, y)});
  else for (let i = 0; i < n; i++) send({key: up ? "Up" : "Down"});
}
const scrolls = up => up ? term.scrollTop > 0 : term.scrollHeight - term.scrollTop - term.clientHeight > 2;
let touch = null;
term.addEventListener("touchstart", e => { const p = e.touches[0]; touch = e.touches.length === 1 ? {x: p.clientX, y: p.clientY, x0: p.clientX, y0: p.clientY, at: Date.now(), left: 0} : null; }, {passive: true});
term.addEventListener("touchmove", e => {
  if (!touch || !meta || e.touches.length !== 1) return;
  const p = e.touches[0], dy = p.clientY - touch.y;
  if (Math.abs(p.clientY - touch.y0) + Math.abs(p.clientX - touch.x0) > 8) touch.moved = true;
  if (meta.alt && touch.moved && Math.abs(p.clientY - touch.y0) > Math.abs(p.clientX - touch.x0) && (touch.own || !scrolls(dy > 0))) {
    touch.own = true; e.preventDefault();
    touch.left += dy / (lh * (meta.mouse ? 2 : 1));
    const n = Math.trunc(touch.left);
    if (n) { touch.left -= n; wheel(n > 0, Math.min(20, Math.abs(n)), p.clientX, p.clientY); }
  }
  touch.y = p.clientY;
}, {passive: false});
let spun = 0;
term.addEventListener("wheel", e => {
  if (!meta || !meta.alt || scrolls(e.deltaY < 0) || !e.deltaY) return;
  e.preventDefault();
  spun += e.deltaY / (e.deltaMode ? 3 : 60);
  const n = Math.trunc(spun);
  if (n) { spun -= n; wheel(n < 0, Math.min(20, Math.abs(n)), e.clientX, e.clientY); }
}, {passive: false});
term.addEventListener("click", e => {
  if (!meta || getSelection().toString() || touch && (touch.moved || Date.now() - touch.at > 500)) return;
  if (meta.mouse) send({mouse: 0, ...cellAt(e.clientX, e.clientY)});
  if (desk && writes) text.focus({preventScroll: true});
});

// ------------------------------------------------------------------ going on

function screenSize() {                                         // iOS keeps the page's height when its keyboard comes up
  const v = visualViewport;
  $("app").style.height = v.height + "px"; $("app").style.top = v.offsetTop + "px";
}
if (window.visualViewport) { visualViewport.addEventListener("resize", screenSize); visualViewport.addEventListener("scroll", screenSize); }
function refresh() {
  if (guest || document.hidden || $("app").hidden || pane && !wide.matches) return;
  loadState().catch(() => {});
}
setInterval(refresh, 3000);
setInterval(() => { if (!guest && !document.hidden && !$("app").hidden && (!pane || wide.matches)) loadSessions().catch(() => {}); }, 20000);
function wake() { if (!document.hidden && pane && Date.now() - heard > 15000) { $("offline").hidden = false; connect(); } }
setInterval(wake, 5000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { wake(); refresh(); } });

async function begin() {
  await loadState();
  $("app").hidden = false; $("trust").hidden = location.protocol !== "https:" || deck.ca === false; drawFilter(); route();
  loadSessions().catch(oops);
}
const t = location.hash.match(/^#t=/) && tokenIn(location.hash), s = location.hash.match(/^#s=([\w-]+)/);
if (s) beGuest(s[1]);                                           // the link stays in the address bar, to be kept or passed on
else if (t) { history.replaceState(null, "", "/"); useToken(t); }
else begin().catch(e => { if (e.message !== "sign in") { oops(e); setTimeout(() => location.reload(), 3000); } });
