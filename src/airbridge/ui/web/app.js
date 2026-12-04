import { Radar } from "./radar.js";
import { Wave } from "./wave.js";

const $ = (sel) => document.querySelector(sel);
const GLYPH = { queued: "·", sent: "○", delivered: "●", failed: "×" };
const MAX_FILE = 8 * 1024 * 1024;

const state = {
  me: null,
  fp: null,
  nearby: [],
  contacts: [],
  links: {},
  transports: {},
  screen: null,
  current: null, // fp of the open chat
  log: new Map(), // msg id -> li, for the open chat
  lastDay: null,
  pair: null, // {fp, callsign, code, stage}
};

// connection to the core -------------------------------------------------------

class Core {
  constructor() {
    this.token = location.hash.slice(1);
    this.seq = 0;
    this.waiting = new Map();
    this.handlers = {};
    this.onOpen = () => {};
  }

  connect() {
    this.ws = new WebSocket(`ws://${location.host}/ws?t=${encodeURIComponent(this.token)}`);
    this.ws.onopen = () => this.onOpen();
    this.ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.event) return this.handlers[m.event]?.(m.data);
      const w = this.waiting.get(m.id);
      if (!w) return;
      this.waiting.delete(m.id);
      m.ok ? w.resolve(m.result) : w.reject(new Error(m.error));
    };
    this.ws.onclose = () => {
      for (const w of this.waiting.values()) w.reject(new Error("lost the core"));
      this.waiting.clear();
      setTimeout(() => this.connect(), 800);
    };
  }

  call(cmd, args = {}) {
    return new Promise((resolve, reject) => {
      if (this.ws?.readyState !== WebSocket.OPEN) return reject(new Error("not connected"));
      const id = ++this.seq;
      this.waiting.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, cmd, args }));
    });
  }

  on(event, fn) { this.handlers[event] = fn; }
}

const core = new Core();

// small pieces -----------------------------------------------------------------

let toastTimer;
function toast(text, err = false) {
  const t = $("#toast");
  t.textContent = text;
  t.classList.toggle("err", err);
  t.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("on"), 4200);
}

function plainError(e) {
  const m = String(e?.message || e);
  if (/not nearby|no usable transport|could not reach/.test(m)) return "can't reach that device right now.";
  if (/not paired/.test(m)) return "pair with them first.";
  return m.toLowerCase();
}

// a bare input line with a block cursor
function lineInput(wrapper) {
  const input = wrapper.querySelector("input");
  const echo = wrapper.querySelector(".echo");
  const render = () => {
    const v = input.value;
    const at = input.selectionStart ?? v.length;
    echo.replaceChildren(
      document.createTextNode(v.slice(0, at)),
      Object.assign(document.createElement("span"), { className: "caret" }),
      document.createTextNode(v.slice(at)),
    );
  };
  for (const ev of ["input", "keyup", "click", "select"]) input.addEventListener(ev, render);
  document.addEventListener("selectionchange", () => document.activeElement === input && render());
  input.addEventListener("focus", () => { wrapper.classList.add("focused"); render(); });
  input.addEventListener("blur", () => wrapper.classList.remove("focused"));
  wrapper.addEventListener("click", () => input.focus());
  render();
  return { input, render };
}

function grain() {
  const c = document.createElement("canvas");
  c.width = c.height = 160;
  const ctx = c.getContext("2d");
  const img = ctx.createImageData(160, 160);
  for (let i = 0; i < img.data.length; i += 4) {
    const v = Math.random() * 255;
    img.data[i] = img.data[i + 1] = img.data[i + 2] = v;
    img.data[i + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  $("#grain").style.backgroundImage = `url(${c.toDataURL()})`;
}

function contact(fp) { return state.contacts.find((c) => c.fp === fp); }
function nameOf(fp) {
  return contact(fp)?.callsign || state.nearby.find((d) => d.fp === fp)?.callsign || fp.slice(0, 6);
}

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  for (const b of document.querySelectorAll("[data-theme-set]")) {
    b.setAttribute("aria-pressed", String(b.dataset.themeSet === theme));
  }
}

// screens ----------------------------------------------------------------------

const radar = new Radar($("#radar-canvas"), pick);
const wave = new Wave($("#wave-canvas"));
const inputs = {};

function show(name) {
  state.screen = name;
  for (const s of document.querySelectorAll(".screen")) s.classList.toggle("on", s.id === name);
  name === "radar" ? radar.start() : radar.stop();
  name === "chat" ? wave.start() : wave.stop();
  if (name === "onboard") setTimeout(() => inputs.callsign.input.focus(), 50);
  if (name === "chat") setTimeout(() => inputs.chat.input.focus(), 50);
  if (name !== "chat") state.current = null;
}

function updateTitle() {
  const n = state.contacts.reduce((a, c) => a + (c.unread || 0), 0);
  document.title = n ? `(${n}) airbridge` : "airbridge";
}

function renderRadar() {
  const list = state.nearby.map((d) => ({ ...d, connected: !!state.links[d.fp] }));
  radar.set(list);
  const n = list.length;
  $("#signal-count").textContent = `${n} signal${n === 1 ? "" : "s"}`;

  const t = state.transports;
  const parts = Object.entries(t).map(([k, v]) =>
    `<span class="${v.ok ? "live" : "err"}">${k} ${v.ok ? "●" : "○"}</span>`);
  $("#links-status").innerHTML = parts.join("&nbsp;&nbsp;") || '<span class="dim">starting…</span>';

  const broken = Object.values(t).find((v) => !v.ok);
  const hint = $("#radar-hint");
  hint.classList.toggle("err", !!broken);
  hint.textContent = broken ? broken.message
    : n ? "click a signal to pair, or a paired one to talk."
    : "listening… nothing in range yet.";

  const ul = $("#contact-list");
  ul.replaceChildren(...state.contacts.map((c) => {
    const li = document.createElement("li");
    const link = state.links[c.fp];
    li.innerHTML = `<span class="name"></span><span class="state ${link ? "live" : "dim"}">${
      link || "away"}</span>${c.unread ? `<span class="unread">${c.unread} new</span>` : ""}`;
    li.querySelector(".name").textContent = c.callsign;
    li.addEventListener("click", () => openChat(c.fp));
    return li;
  }));
  updateTitle();
}

function pick(d) {
  if (d.paired) return openChat(d.fp);
  state.pair = { fp: d.fp, callsign: d.callsign, code: null, stage: "calling" };
  renderPair();
  show("pair");
  core.call("pair", { fp: d.fp }).catch((e) => {
    if (state.pair?.fp === d.fp && state.pair.stage === "calling") {
      failPair(plainError(e));
    }
  });
}

function renderPair() {
  const p = state.pair;
  if (!p) return;
  $("#pair-name").textContent = p.callsign || p.fp.slice(0, 6);
  const code = $("#pair-code");
  const q = $("#pair-question");
  const note = $("#pair-note");
  note.classList.remove("err");
  if (p.stage === "calling") {
    code.className = "serif code waiting";
    code.textContent = "calling…";
    q.hidden = true;
    note.textContent = "";
  } else {
    code.className = "serif code";
    code.innerHTML = `${p.code.slice(0, 3)}<span class="gap"></span>${p.code.slice(3)}`;
    q.hidden = p.stage !== "code";
    note.textContent = p.stage === "waiting" ? `waiting for ${p.callsign} to answer…` : "";
  }
}

function failPair(reason) {
  const note = $("#pair-note");
  $("#pair-question").hidden = true;
  note.textContent = reason;
  note.classList.add("err");
  if (state.pair) state.pair.stage = "failed";
  setTimeout(() => { if (state.pair?.stage === "failed") { state.pair = null; show("radar"); } }, 2600);
}

function answerPair(ok) {
  const p = state.pair;
  if (!p || p.stage !== "code") return;
  core.call("confirm_pair", { fp: p.fp, ok }).catch(() => {});
  if (ok) { p.stage = "waiting"; renderPair(); }
  else { state.pair = null; show("radar"); }
}

// chat -------------------------------------------------------------------------

function fmtTime(ms) {
  const d = new Date(ms);
  return d.toTimeString().slice(0, 8);
}

function fmtSize(n) {
  if (n < 1024) return `${n} b`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} kb`;
  return `${(n / 1024 / 1024).toFixed(1)} mb`;
}

function fileBody(li, m) {
  let f;
  try { f = JSON.parse(m.body); } catch { f = { name: "file", size: 0, mime: "" }; }
  const body = li.querySelector(".body");
  body.replaceChildren();
  const name = Object.assign(document.createElement("span"), { className: "file", textContent: f.name });
  name.title = "show in folder";
  name.addEventListener("click", () => core.call("reveal", { id: m.id }).catch((e) => toast(plainError(e), true)));
  body.append(name, Object.assign(document.createElement("span"), { className: "size", textContent: fmtSize(f.size) }));
  if (/^image\/(png|jpeg|gif|webp|heic|bmp)$/.test(f.mime)) {
    const img = Object.assign(document.createElement("img"), {
      className: "preview", alt: f.name, loading: "lazy",
      src: `/files/${m.id}?t=${encodeURIComponent(core.token)}`,
    });
    img.addEventListener("click", () => name.click());
    li.append(img);
  }
}

function progress(d) {
  if (state.current !== d.contact) return;
  let li = state.log.get(d.id);
  if (!li && d.dir === "in") {
    li = document.createElement("li");
    li.className = "in pending";
    li.innerHTML = '<span class="t meta"></span><span class="who meta"></span><span class="body"></span><span class="st meta"></span>';
    li.querySelector(".t").textContent = fmtTime(Date.now());
    li.querySelector(".who").textContent = nameOf(d.contact);
    li.querySelector(".body").textContent = "receiving…";
    $("#log").append(li);
    state.log.set(d.id, li);
  }
  if (!li) return;
  let bar = li.querySelector(".bar");
  if (!bar) { bar = Object.assign(document.createElement("span"), { className: "bar" }); li.append(bar); }
  bar.style.width = `${(100 * d.done) / d.total}%`;
  bar.classList.toggle("done", d.done >= d.total);
}

function appendLine(m) {
  const existing = state.log.get(m.id);
  if (existing?.classList.contains("pending")) { existing.remove(); state.log.delete(m.id); }
  else if (existing) return updateLine(m.id, m.status);
  const log = $("#log");
  log.querySelector("li.sys")?.remove();
  const day = new Date(m.at).toDateString();
  if (day !== state.lastDay) {
    state.lastDay = day;
    const sep = document.createElement("li");
    sep.className = "day meta";
    sep.textContent = new Date(m.at).toLocaleDateString(undefined,
      { weekday: "long", day: "numeric", month: "long" }).toLowerCase();
    log.append(sep);
  }
  const li = document.createElement("li");
  li.className = m.dir;
  const who = m.dir === "out" ? state.me : nameOf(m.contact);
  li.innerHTML = '<span class="t meta"></span><span class="who meta"></span>'
    + '<span class="body"></span><span class="st meta"></span>';
  li.querySelector(".t").textContent = fmtTime(m.at);
  li.querySelector(".who").textContent = who;
  if (m.kind === "file") fileBody(li, m);
  else li.querySelector(".body").textContent = m.body;
  const st = li.querySelector(".st");
  if (m.dir === "out") {
    st.textContent = GLYPH[m.status] || "";
    st.className = `st meta ${m.status}`;
    st.title = m.status;
  }
  log.append(li);
  state.log.set(m.id, li);
  const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 160;
  if (nearBottom || m.dir === "out") log.scrollTop = log.scrollHeight;
}

function updateLine(id, status) {
  const li = state.log.get(id);
  const st = li?.querySelector(".st");
  if (!st || !li.classList.contains("out")) return;
  st.textContent = GLYPH[status] || "";
  st.className = `st meta ${status}`;
  st.title = status;
}

function renderChatHead() {
  const fp = state.current;
  if (!fp) return;
  const link = state.links[fp] || null;
  $("#chat-name").textContent = nameOf(fp);
  $("#chat-meta").textContent = `${fp} · ${link
    ? `linked over ${link}, encrypted`
    : "away. messages wait here and go out when they're back."}`;
  $("#wave-label").textContent = link || "no link";
  $("#wave-label").className = `meta ${link ? "live" : "dim"}`;
  wave.link = link;
}

async function openChat(fp) {
  state.current = fp;
  state.log.clear();
  state.lastDay = null;
  $("#log").replaceChildren();
  renderChatHead();
  show("chat");
  state.current = fp;
  try {
    const msgs = await core.call("messages", { fp });
    if (state.current !== fp) return;
    for (const m of msgs) appendLine(m);
    if (!msgs.length) {
      const li = document.createElement("li");
      li.className = "sys meta";
      li.textContent = "channel open. say something.";
      $("#log").append(li);
    }
    markRead(fp);
  } catch (e) { toast(plainError(e), true); }
}

function markRead(fp) {
  core.call("mark_read", { fp }).catch(() => {});
  const c = contact(fp);
  if (c) c.unread = 0;
  updateTitle();
}

async function send() {
  const input = inputs.chat.input;
  const text = input.value.trim();
  if (!text || !state.current) return;
  input.value = "";
  inputs.chat.render();
  wave.pulse();
  try {
    appendLine(await core.call("send", { fp: state.current, text }));
  } catch (e) {
    input.value = text;
    inputs.chat.render();
    toast(plainError(e), true);
  }
}

async function sendFiles(list) {
  if (!state.current) return;
  for (const f of list) {
    if (f.size > MAX_FILE) { toast(`${f.name} is too big. the limit is 8 mb.`, true); continue; }
    const buf = new Uint8Array(await f.arrayBuffer());
    let bin = "";
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
    wave.pulse();
    try {
      appendLine(await core.call("send_file", { fp: state.current, name: f.name, data: btoa(bin) }));
    } catch (e) { toast(plainError(e), true); }
  }
}

// overlays ---------------------------------------------------------------------

let diagTimer;
function openOverlay(id) {
  closeOverlays();
  const el = $(`#${id}`);
  el.hidden = false;
  if (id === "settings") renderSettings();
  if (id === "diag") { refreshDiag(); diagTimer = setInterval(refreshDiag, 1000); }
}

function closeOverlays() {
  clearInterval(diagTimer);
  let closed = false;
  for (const o of document.querySelectorAll(".overlay")) {
    if (!o.hidden) closed = true;
    o.hidden = true;
  }
  return closed;
}

function confirmButton(btn, label, action) {
  btn.addEventListener("click", () => {
    if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = label; action(); return; }
    btn.dataset.armed = "1";
    btn.textContent = "[sure?]";
    setTimeout(() => { delete btn.dataset.armed; btn.textContent = label; }, 3000);
  });
}

function renderSettings() {
  inputs.settings.input.value = state.me || "";
  inputs.settings.render();
  $("#me-fp").textContent = state.fp;
  const ul = $("#forget-list");
  if (!state.contacts.length) {
    ul.innerHTML = '<li class="dim">nobody yet.</li>';
    return;
  }
  ul.replaceChildren(...state.contacts.map((c) => {
    const li = document.createElement("li");
    li.innerHTML = '<span class="paper"></span><button class="word danger dim">[forget]</button>';
    li.querySelector("span").textContent = c.callsign;
    confirmButton(li.querySelector("button"), "[forget]", async () => {
      await core.call("forget", { fp: c.fp });
      toast(`forgot ${c.callsign}. you'd need to pair again.`);
    });
    return li;
  }));
}

function pad(k, w = 22) { return (k + " ").padEnd(w, "."); }

async function refreshDiag() {
  try {
    const d = await core.call("diagnostics");
    const m = d.metrics;
    const pct = (x) => (x == null ? "—" : `${(x * 100).toFixed(1)}%`);
    const ms = (x) => (x == null ? "—" : `${Math.round(x)} ms`);
    const lines = [
      `${pad("device")} ${d.me}   key in ${d.key_store}`,
      `${pad("version")} ${d.version}`,
      ...Object.entries(d.transports).map(([k, v]) => `${pad(k)} ${v.ok ? "up" : "down"} · ${v.message}`),
      "",
      ...(d.links.length ? d.links.map((l) =>
        `${pad("link " + nameOf(l.fp))} ${l.transport} · mtu ${l.mtu}${l.rssi != null ? ` · rssi ${l.rssi} dBm` : ""} · ${l.version || "older build"}`)
        : [`${pad("links")} none`]),
      "",
      `${pad("delivery rate")} ${pct(m.delivery_rate)}   (${m.messages_delivered} delivered, ${m.messages_failed} given up on a link)`,
      `${pad("latency avg / p95")} ${ms(m.latency_avg_ms)} / ${ms(m.latency_p95_ms)}`,
      `${pad("retries")} ${m.retries}   (${m.chunks_retransmitted} chunks resent)`,
      `${pad("outbox")} ${d.outbox} waiting`,
      `${pad("frames out / in / bad")} ${m.frames_sent} / ${m.frames_received} / ${m.frames_bad}`,
      `${pad("dupes dropped")} ${m.duplicates_dropped}`,
      `${pad("replays rejected")} ${m.replays_rejected}`,
      `${pad("auth failures")} ${m.auth_failures}`,
      `${pad("transport switches")} ${m.transport_switches}`,
    ];
    $("#diag-body").textContent = lines.join("\n");
  } catch (e) {
    $("#diag-body").textContent = plainError(e);
  }
}

// events from the core -------------------------------------------------------

core.on("nearby", (d) => { state.nearby = d.devices; renderRadar(); });
core.on("contacts", (d) => {
  state.contacts = d.contacts;
  renderRadar();
  if (!$("#settings").hidden) renderSettings();
  if (state.current && !contact(state.current)) show("radar");
});
core.on("transport_status", (d) => {
  state.transports[d.transport] = { ok: d.ok, message: d.message };
  renderRadar();
});
core.on("peer_up", (d) => {
  state.links[d.fp] = d.transport;
  renderRadar();
  if (state.current === d.fp) renderChatHead();
});
core.on("version_mismatch", (d) => {
  toast(`version mismatch with ${nameOf(d.fp)}: ${d.mine} vs ${d.theirs}. update both with git pull && make setup.`, true);
});
core.on("peer_down", (d) => {
  delete state.links[d.fp];
  renderRadar();
  if (state.current === d.fp) renderChatHead();
});
core.on("pair_request", (d) => {
  state.pair = { fp: d.fp, callsign: d.callsign, code: d.code, stage: "code" };
  closeOverlays();
  renderPair();
  show("pair");
});
core.on("paired", async (d) => {
  const h = await core.call("hello");
  state.contacts = h.contacts;
  state.pair = null;
  openChat(d.fp);
});
core.on("pair_failed", (d) => {
  if (!state.pair || state.pair.fp !== d.fp || d.reason === "you said no") return;
  const why = {
    "they said no": "they said no.",
    "no answer": "no answer. try again when you're both looking.",
    "the link dropped": "the signal dropped. try again closer.",
  }[d.reason] || d.reason;
  failPair(why);
});
core.on("message", (d) => {
  const m = d.message;
  if (state.current === m.contact) {
    appendLine(m);
    if (m.dir === "in" && document.hasFocus()) markRead(m.contact);
  } else if (m.dir === "in") {
    const c = contact(m.contact);
    if (c) c.unread = (c.unread || 0) + 1;
    renderRadar();
    const what = m.kind === "file" ? "sent a file" : m.body.slice(0, 60);
    toast(`${nameOf(m.contact)}: ${what}`);
  }
});
core.on("progress", progress);
core.on("status", (d) => { if (state.current === d.contact) updateLine(d.id, d.status); });

core.onOpen = async () => {
  const h = await core.call("hello");
  state.me = h.callsign;
  state.fp = h.fp;
  state.nearby = h.nearby;
  state.contacts = h.contacts;
  state.links = h.links;
  state.transports = h.transports;
  setTheme(h.theme);
  $("#me-callsign").textContent = h.callsign || "";
  renderRadar();
  if (!h.callsign) show("onboard");
  else if (!state.screen || state.screen === "onboard") show("radar");
};

// input ----------------------------------------------------------------------

inputs.callsign = lineInput($('[data-for="callsign-input"]'));
inputs.chat = lineInput($('[data-for="chat-input"]'));
inputs.settings = lineInput($('[data-for="settings-callsign"]'));

inputs.callsign.input.addEventListener("keydown", async (e) => {
  if (e.key !== "Enter") return;
  try {
    state.me = await core.call("set_callsign", { callsign: inputs.callsign.input.value });
    $("#me-callsign").textContent = state.me;
    show("radar");
  } catch (err) { toast(plainError(err), true); }
});
inputs.chat.input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});
inputs.settings.input.addEventListener("keydown", async (e) => {
  if (e.key !== "Enter") return;
  try {
    state.me = await core.call("set_callsign", { callsign: inputs.settings.input.value });
    $("#me-callsign").textContent = state.me;
    toast(`you're ${state.me} now.`);
  } catch (err) { toast(plainError(err), true); }
});

$("#pair-yes").addEventListener("click", () => answerPair(true));
$("#pair-no").addEventListener("click", () => answerPair(false));
$("#chat-back").addEventListener("click", () => show("radar"));
for (const b of document.querySelectorAll("[data-close]")) b.addEventListener("click", closeOverlays);
for (const b of document.querySelectorAll("[data-theme-set]")) {
  b.addEventListener("click", async () => setTheme(await core.call("set_theme", { theme: b.dataset.themeSet })));
}
$("#export-history").addEventListener("click", async () => {
  const json = await core.call("export_history");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([json], { type: "application/json" }));
  a.download = `airbridge-history-${new Date().toISOString().slice(0, 10)}.json`;
  a.click();
  toast("history exported.");
});
confirmButton($("#clear-history"), "[clear]", async () => {
  await core.call("clear_history");
  toast("history cleared.");
});

addEventListener("keydown", (e) => {
  const mod = e.metaKey || e.ctrlKey;
  if (mod && e.key === ",") { e.preventDefault(); openOverlay("settings"); return; }
  if (mod && e.shiftKey && e.key.toLowerCase() === "d") { e.preventDefault(); openOverlay("diag"); return; }
  if (mod && e.key.toLowerCase() === "o" && state.screen === "chat") { e.preventDefault(); $("#file-pick").click(); return; }
  if (e.key === "Escape") {
    if (closeOverlays()) return;
    if (state.screen === "pair") {
      if (state.pair?.stage === "code") answerPair(false);
      else { state.pair = null; show("radar"); }
    } else if (state.screen === "chat") show("radar");
  }
  if (state.screen === "pair" && state.pair?.stage === "code") {
    if (e.key === "y") answerPair(true);
    if (e.key === "n") answerPair(false);
  }
});
addEventListener("focus", () => {
  core.call("focus", { focused: true }).catch(() => {});
  if (state.current) markRead(state.current);
});
addEventListener("blur", () => core.call("focus", { focused: false }).catch(() => {}));

const chatEl = $("#chat");
chatEl.addEventListener("dragover", (e) => { e.preventDefault(); chatEl.classList.add("dropping"); });
chatEl.addEventListener("dragleave", (e) => { if (e.target === chatEl) chatEl.classList.remove("dropping"); });
chatEl.addEventListener("drop", (e) => {
  e.preventDefault();
  chatEl.classList.remove("dropping");
  sendFiles([...e.dataTransfer.files]);
});
$("#file-pick").addEventListener("change", (e) => { sendFiles([...e.target.files]); e.target.value = ""; });

grain();
core.connect();
