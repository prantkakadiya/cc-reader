// The page: performs Player commands (audio, DOM) and feeds events back in.
// All playback rules live in player.js.
import { initialState, step, hasUnheard, currentLine, isSession, sessionOf } from "./player.js";

const $ = (id) => document.getElementById(id);
const CODE = 1, BOLD = 2, EM = 4, STRIKE = 8, LINK = 16;

// ---- per-viewer conveniences (never required) -------------------------------------
const store = {
  get(k, d) {
    try { const v = localStorage.getItem("ccr." + k); return v === null ? d : JSON.parse(v); } catch { return d; }
  },
  set(k, v) { try { localStorage.setItem("ccr." + k, JSON.stringify(v)); } catch { /* private mode */ } },
};

let state = initialState({ mode: store.get("mode"), follow: store.get("follow"), speed: store.get("speed") });
let voice = store.get("voice", null);
let voices = [];
let defaultVoice = "af_heart";

const docs = new Map();      // doc key -> { blocks: [], byId: Map, spoken: Map(lineId -> text) }
const sessions = new Map();  // id -> session json, in first-seen order (stable tab order)
const agents = new Map();    // session id -> [{agentId, agentType, description, status, toolUseId}]
let ws = null;

// ---- state machine plumbing ----------------------------------------------------------
function dispatch(ev) {
  const [s, cmds] = step(state, ev);
  const changed = s.mode !== state.mode || s.follow !== state.follow || s.speed !== state.speed;
  state = s;
  if (changed) { store.set("mode", s.mode); store.set("follow", s.follow); store.set("speed", s.speed); }
  for (const c of cmds) perform(c);
  renderChrome();
}

// ---- audio ------------------------------------------------------------------------------
const audio = $("audio");
audio.preservesPitch = true;
const clipCache = new Map(); // voice\ntext -> Promise<{url, words, duration}>
let playToken = 0;
let current = null; // { doc, lineId, clip }

function currentVoice() { return voices.includes(voice) ? voice : defaultVoice; }

function getClip(doc, lineId) {
  const text = docs.get(doc)?.spoken.get(lineId);
  if (!text) return Promise.reject(new Error("unknown line"));
  const key = currentVoice() + "\n" + text;
  if (!clipCache.has(key)) {
    const p = fetch("/api/clip", {
      method: "POST",
      headers: { "content-type": "application/json", "x-cc-reader": "1" },
      body: JSON.stringify({ text, voice: currentVoice() }),
    }).then(async (r) => {
      if (!r.ok) throw new Error(await r.text());
      const j = await r.json();
      const bytes = Uint8Array.from(atob(j.audio), (c) => c.charCodeAt(0));
      return { url: URL.createObjectURL(new Blob([bytes], { type: "audio/ogg" })), words: j.words, duration: j.duration };
    });
    p.catch(() => clipCache.delete(key));
    clipCache.set(key, p);
    if (clipCache.size > 400) {
      const [oldKey, old] = clipCache.entries().next().value;
      clipCache.delete(oldKey);
      old.then((c) => URL.revokeObjectURL(c.url)).catch(() => {});
    }
  }
  return clipCache.get(key);
}

function clearClipCache() {
  for (const p of clipCache.values()) p.then((c) => URL.revokeObjectURL(c.url)).catch(() => {});
  clipCache.clear();
}

// Upcoming Lines are prepared one at a time, and only while nothing is waiting
// for the Line about to play, so a click never queues behind prefetches.
let prefetchQueue = [];
let prefetchBusy = false;
let playPending = false;

function pumpPrefetch() {
  if (prefetchBusy || playPending || !prefetchQueue.length) return;
  const { doc, id } = prefetchQueue.shift();
  prefetchBusy = true;
  getClip(doc, id).catch(() => {}).finally(() => { prefetchBusy = false; pumpPrefetch(); });
}

function perform(c) {
  switch (c.type) {
    case "play": {
      const token = ++playToken;
      current = { doc: c.doc, lineId: c.lineId, clip: null };
      highlightLine();
      playPending = true;
      const pending = getClip(c.doc, c.lineId);
      pending.catch(() => {}).finally(() => { if (token === playToken) { playPending = false; pumpPrefetch(); } });
      pending.then((clip) => {
        if (token !== playToken) return;
        current.clip = clip;
        audio.src = clip.url;
        audio.playbackRate = state.speed;
        const start = clip.words[c.fromWord]?.[0] ?? 0;
        const go = () => {
          if (token !== playToken) return;
          if (start) audio.currentTime = start;
          if (!state.playing?.paused) audio.play().catch(() => {});
        };
        if (audio.readyState >= 1) go(); else audio.addEventListener("loadedmetadata", go, { once: true });
        setMediaMetadata(c.doc, c.lineId);
      }).catch((e) => {
        if (token !== playToken) return;
        log(`Could not make audio: ${e.message}`);
        dispatch({ type: "clipFailed" });
      });
      break;
    }
    case "stopAudio":
      playToken++;
      playPending = false;
      prefetchQueue = [];
      current = null;
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      highlightLine();
      break;
    case "pause": audio.pause(); break;
    case "resume": if (audio.src) audio.play().catch(() => {}); break;
    case "rate": audio.playbackRate = c.speed; break;
    case "prefetch":
      prefetchQueue = c.lineIds.map((id) => ({ doc: c.doc, id }));
      pumpPrefetch();
      break;
    case "view":
      send({ type: "view", doc: c.doc }); // the server follows a Subagent run only while it is shown
      renderDoc();
      break;
  }
}

audio.addEventListener("ended", () => { if (current) dispatch({ type: "clipEnded" }); });
audio.addEventListener("error", () => { if (current && audio.getAttribute("src")) dispatch({ type: "clipFailed" }); });
audio.addEventListener("play", tick);

// ---- highlighting -------------------------------------------------------------------------
let litWord = -1;

function lineEl(doc, lineId) {
  if (doc !== state.view) return null;
  return document.querySelector(`#doc [data-line="${CSS.escape(lineId)}"]`);
}

function highlightLine() {
  document.querySelectorAll("#doc .line.current").forEach((e) => e.classList.remove("current"));
  document.querySelectorAll("#doc .w.on").forEach((e) => e.classList.remove("on"));
  litWord = -1;
  if (!current) return;
  const el = lineEl(current.doc, current.lineId);
  if (!el) return;
  el.classList.add("current");
  const r = el.getBoundingClientRect();
  const box = $("reader").getBoundingClientRect();
  if (r.top < box.top + 40 || r.bottom > box.bottom - 40) el.scrollIntoView({ block: "center", behavior: "smooth" });
}

function tick() {
  if (current?.clip && !audio.paused) {
    const t = audio.currentTime;
    const words = current.clip.words;
    let idx = -1;
    for (let k = 0; k < words.length; k++) {
      if (t >= words[k][0] - 0.02) idx = k; else break;
    }
    if (idx !== litWord) {
      const el = lineEl(current.doc, current.lineId);
      if (el) {
        el.querySelectorAll(".w.on").forEach((e) => e.classList.remove("on"));
        if (idx >= 0) el.querySelectorAll(`.w[data-w="${idx}"]`).forEach((e) => e.classList.add("on"));
      }
      litWord = idx;
    }
  }
  if (!audio.paused) requestAnimationFrame(tick);
}

// ---- media keys --------------------------------------------------------------------------
function setMediaMetadata(doc, lineId) {
  if (!("mediaSession" in navigator)) return;
  const text = docs.get(doc)?.spoken.get(lineId) || "";
  const s = sessions.get(sessionOf(doc));
  navigator.mediaSession.metadata = new MediaMetadata({ title: text.slice(0, 120), artist: s ? s.project : "cc-reader" });
}
if ("mediaSession" in navigator) {
  const ms = navigator.mediaSession;
  const toggle = () => { if (state.playing) dispatch({ type: "togglePause" }); };
  ms.setActionHandler("play", toggle);
  ms.setActionHandler("pause", toggle);
  ms.setActionHandler("nexttrack", () => dispatch({ type: "moveLine", dir: 1 }));
  ms.setActionHandler("previoustrack", () => dispatch({ type: "moveLine", dir: -1 }));
}

// ---- documents -------------------------------------------------------------------------------
function playerLines(d) {
  const out = [];
  for (const b of d.blocks) {
    if (b.readable) for (const l of b.lines) out.push({ id: l.id, auto: true, table: null });
    else if (b.kind === "table") for (const l of b.lines) out.push({ id: l.id, auto: false, table: b.id });
  }
  return out;
}

function upsertBlocks(key, blocks, initial) {
  let d = docs.get(key);
  if (!d || initial) {
    d = { blocks: [], byId: new Map(), spoken: new Map() };
    docs.set(key, d);
  }
  const changed = [];
  for (const b of blocks) {
    if (d.byId.has(b.id)) {
      const i = d.blocks.indexOf(d.byId.get(b.id));
      d.blocks[i] = b;
    } else {
      d.blocks.push(b);
    }
    d.byId.set(b.id, b);
    for (const l of b.lines) d.spoken.set(l.id, l.spoken);
    changed.push(b);
  }
  return { d, changed };
}

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (v !== undefined && v !== null) e.setAttribute(k, v);
  }
  for (const k of kids) if (k !== null && k !== undefined) e.append(k);
  return e;
}

function renderTokens(line) {
  const frag = document.createDocumentFragment();
  const toks = line.tokens;
  for (let i = 0; i < toks.length; i++) {
    const [text, w, flags, href] = toks[i];
    if (w < 0 && !flags && !text.trim()) { frag.append(text); continue; }
    let node = document.createTextNode(text);
    if (flags & CODE) node = el("code", {}, node);
    if (flags & BOLD) node = el("strong", {}, node);
    if (flags & EM) node = el("em", {}, node);
    if (flags & STRIKE) node = el("s", {}, node);
    const span = el("span", { class: "w" + (flags & LINK ? " lnk" : ""), "data-w": w >= 0 ? w : null, title: href || null }, node);
    frag.append(span);
    const next = toks[i + 1];
    if (flags & LINK && href && !(next && next[3] === href)) {
      frag.append(el("a", { class: "out", href, target: "_blank", rel: "noopener noreferrer", title: href, text: "↗" }));
    }
  }
  return frag;
}

function lineSpan(line, tag = "span") {
  return el(tag, { class: "line", "data-line": line.id }, renderTokens(line));
}

function agentFor(sid, block) {
  const list = agents.get(sid) || [];
  return list.find((a) => a.agentId === block.agentId || (block.toolUseId && a.toolUseId === block.toolUseId));
}

function renderBlock(b, docKey) {
  let node;
  switch (b.kind) {
    case "prose": {
      node = el("p", { class: "prose" });
      b.lines.forEach((l, i) => { if (i) node.append(" "); node.append(lineSpan(l)); });
      break;
    }
    case "quote": {
      node = el("blockquote");
      b.lines.forEach((l, i) => { if (i) node.append(" "); node.append(lineSpan(l)); });
      break;
    }
    case "heading":
      node = el("h" + Math.min(6, Math.max(1, b.level)), {}, ...b.lines.map((l) => lineSpan(l)));
      break;
    case "item":
      node = el("div", { class: "item", style: `margin-left:${(b.depth - 1) * 1.4}em` },
        el("span", { class: "marker", text: b.marker || "" }), ...b.lines.map((l) => lineSpan(l)));
      break;
    case "code":
      node = el("div", { class: "codeblock" },
        b.lang ? el("span", { class: "lang", text: b.lang }) : null,
        el("pre", {}, el("code", { text: b.text })));
      break;
    case "table": {
      const head = el("thead", {}, el("tr", {}, ...b.header.map((h) => el("th", { text: h }))));
      const body = el("tbody", {}, ...b.lines.map((l) =>
        el("tr", { class: "line", "data-line": l.id }, ...(l.cells || []).map((c) => el("td", { text: c })))));
      node = el("div", { class: "tablewrap" },
        el("button", { class: "readtable", type: "button", "data-table": b.id, text: "▶ Read table" }),
        el("table", {}, head, body));
      break;
    }
    case "tool": {
      node = el("details", { class: "tool" },
        el("summary", { text: "🔧 " + b.summary }),
        el("pre", { text: b.detail }),
        b.result ? el("pre", { text: b.result }) : null);
      break;
    }
    case "prompt":
      node = el("div", { class: "prompt", title: "Click to expand", text: "You: " + b.text });
      break;
    case "subagent": {
      const a = agentFor(sessionOf(docKey), b); // the server's entry carries the run's doc key
      node = el("div", { class: "agentref" },
        `🤖 ${b.agentType} · ${b.description} `,
        a ? el("button", { type: "button", class: "agent-play", "data-doc": a.doc, text: "▶" }) : null);
      break;
    }
    case "rule":
      node = el("hr");
      break;
    default:
      node = el("div");
  }
  node.dataset.block = b.id;
  return node;
}

function renderDoc() {
  const root = $("doc");
  root.replaceChildren();
  const key = state.view;
  $("empty").hidden = sessions.size > 0;
  const isAgent = key && !isSession(key);
  $("crumb").hidden = !isAgent;
  if (isAgent) {
    const a = (agents.get(sessionOf(key)) || []).find((x) => x.doc === key);
    $("crumb-title").textContent = a ? `🤖 ${a.agentType} · ${a.description}` : "🤖 Subagent";
  }
  const d = key && docs.get(key);
  if (d) {
    const frag = document.createDocumentFragment();
    for (const b of d.blocks) frag.append(renderBlock(b, key));
    root.append(frag);
    if (isSession(key)) $("reader").scrollTop = $("reader").scrollHeight;
  }
  highlightLine();
  renderSidebar();
}

function patchDoc(key, changed) {
  if (key !== state.view) return;
  const root = $("doc");
  const atBottom = $("reader").scrollHeight - $("reader").scrollTop - $("reader").clientHeight < 80;
  for (const b of changed) {
    const old = root.querySelector(`[data-block="${CSS.escape(b.id)}"]`);
    const node = renderBlock(b, key);
    if (old) old.replaceWith(node); else root.append(node);
  }
  if (atBottom && !current) $("reader").scrollTop = $("reader").scrollHeight;
  highlightLine();
}

// ---- chrome: tabs, sidebar, bar ---------------------------------------------------------------
function renderChrome() {
  const tabs = $("tabs");
  tabs.replaceChildren();
  const viewSid = sessionOf(state.view);
  for (const s of sessions.values()) {
    const key = s.doc;
    const t = el("button", {
      class: "tab" + (s.alert ? " alert" : ""), role: "tab", type: "button", "data-doc": key,
      "aria-selected": String(viewSid === s.id), title: s.alert || s.project,
    }, s.project);
    if (viewSid !== s.id && hasUnheard(state, key)) t.append(el("span", { class: "dot", title: "New output" }));
    tabs.append(t);
  }
  $("speed").textContent = state.speed.toFixed(1) + "×";
  $("follow").checked = state.follow;
  document.querySelectorAll('input[name="mode"]').forEach((r) => (r.checked = r.value === state.mode));
  const cur = currentLine(state);
  $("btn-play").textContent = cur && !cur.paused ? "⏸" : "▶";
  if ("mediaSession" in navigator) navigator.mediaSession.playbackState = cur ? (cur.paused ? "paused" : "playing") : "none";
}

function renderSidebar() {
  const sid = sessionOf(state.view);
  const list = agents.get(sid) || [];
  const ul = $("agents");
  ul.replaceChildren();
  for (const a of list) {
    ul.append(el("li", { class: state.view === a.doc ? "current" : "" },
      el("button", { type: "button", class: "agent-play", "data-doc": a.doc, title: "Open and play", text: "▶" }),
      el("div", { class: "meta" },
        el("div", { text: `${a.agentType}` }),
        el("div", { class: "muted", text: a.description }),
        el("div", { class: "muted", text: a.status === "done" ? "✅ done" : "⏳ running" }))));
  }
  $("no-agents").hidden = list.length > 0;
}

function mb(bytes) { return (bytes / 1024 / 1024).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0); }

function renderStats(s) {
  const dev = $("device");
  const label = { cuda: "🟢 GPU", loading: "⏳ Loading voice…", error: "🔴 Voice error", fake: "⚪ Test voice",
    stopped: "⚪ Voice idle (starts on the next Line)" };
  dev.textContent = label[s.device] || s.device;
  dev.title = [s.deviceLabel, s.reason].filter(Boolean).join(" — ");
  $("gpumem").textContent = s.gpuMemMb ? `GPU ${s.gpuMemMb} MB` : "";
  $("cache").textContent = s.cacheBytes == null ? "" : `Cache ${mb(s.cacheBytes)} MB / ${mb(s.cacheMaxBytes)} MB`;
}

function renderVoices() {
  const sel = $("voice");
  sel.replaceChildren(...voices.map((v) => el("option", { value: v, text: v })));
  sel.value = currentVoice();
}

// ---- logs -----------------------------------------------------------------------------------------
const logLines = [];
function log(line) {
  logLines.push(line);
  if (logLines.length > 500) logLines.shift();
  if (!$("logs").hidden) $("log-lines").textContent = logLines.join("\n");
}

// ---- server connection ------------------------------------------------------------------------------
let turnedOff = false;
let retry = null;
function connect() {
  clearTimeout(retry);
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => { turnedOff = false; $("conn").textContent = "● connected"; };
  ws.onclose = () => {
    $("conn").textContent = turnedOff
      ? "○ Turned off. Run `cc-reader on` to turn it back on."
      : "○ cc-reader is not running";
    retry = setTimeout(connect, 2000); // keeps trying, so the page comes back by itself when it's on again
  };
  ws.onmessage = (e) => onMessage(JSON.parse(e.data));
}

function send(msg) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(msg)); }

function setSessions(list) {
  const ids = new Set(list.map((s) => s.id));
  for (const [id, old] of [...sessions]) if (!ids.has(id)) { sessions.delete(id); docs.delete(old.doc); agents.delete(id); }
  for (const s of list) sessions.set(s.id, s);
  dispatch({ type: "sessions", sessions: list.map((s) => s.id) });
  if (!state.view || !docs.get(state.view)) renderDoc();
}

function onMessage(m) {
  switch (m.type) {
    case "hello":
      logLines.length = 0;
      m.logs.forEach(log);
      if (m.voices.length) { voices = m.voices; }
      defaultVoice = m.defaultVoice;
      renderVoices();
      renderStats(m.stats);
      setSessions(m.sessions);
      if (state.view) send({ type: "view", doc: state.view }); // reconnected: tell it what is shown
      break;
    case "sessions":
      setSessions(m.sessions);
      break;
    case "blocks": {
      const { d, changed } = upsertBlocks(m.doc, m.blocks, m.initial);
      dispatch({ type: "docLines", doc: m.doc, lines: playerLines(d), initial: !!m.initial });
      if (m.initial) {
        if (m.doc === state.view) renderDoc();
        if (!isSession(m.doc)) dispatch({ type: "agentLoaded", doc: m.doc });
      } else {
        patchDoc(m.doc, changed);
      }
      break;
    }
    case "subagents":
      agents.set(m.session, m.agents);
      if (sessionOf(state.view) === m.session) {
        renderSidebar();
        // refresh agent references whose ids are now known
        const d = docs.get(state.view);
        if (d && isSession(state.view)) patchDoc(state.view, d.blocks.filter((b) => b.kind === "subagent"));
      }
      break;
    case "alert":
      log(m.message);
      break;
    case "stats":
      renderStats(m.stats);
      break;
    case "voices":
      voices = m.voices;
      renderVoices();
      break;
    case "log":
      log(m.line);
      break;
    case "off":
      turnedOff = true;
      dispatch({ type: "stop" });
      break;
  }
}

// ---- user input ------------------------------------------------------------------------------------
function openAgent(doc) {
  if (doc) dispatch({ type: "openAgent", doc }); // the "view" command tells the server
}

$("doc").addEventListener("click", (e) => {
  const t = e.target;
  if (t.closest("a.out") || t.closest("details.tool")) return;
  if (String(window.getSelection())) return; // selecting text, not clicking
  const tb = t.closest("button.readtable");
  if (tb) return dispatch({ type: "readTable", doc: state.view, blockId: tb.dataset.table });
  const ap = t.closest("button.agent-play");
  if (ap) return openAgent(ap.dataset.doc);
  const pr = t.closest(".prompt");
  if (pr) return pr.classList.toggle("open");
  const line = t.closest(".line");
  if (!line) return;
  const w = t.closest(".w");
  dispatch({ type: "clickLine", doc: state.view, lineId: line.dataset.line, word: w && w.dataset.w ? +w.dataset.w : 0 });
});

$("agents").addEventListener("click", (e) => {
  const ap = e.target.closest("button.agent-play");
  if (ap) openAgent(ap.dataset.doc);
});

$("tabs").addEventListener("click", (e) => {
  const t = e.target.closest(".tab");
  if (t) { dispatch({ type: "selectTab", doc: t.dataset.doc }); }
});

$("back").addEventListener("click", () => {
  const s = sessions.get(sessionOf(state.view));
  if (s) dispatch({ type: "selectTab", doc: s.doc });
});
$("btn-play").addEventListener("click", () => {
  if (state.playing) dispatch({ type: "togglePause" });
  else dispatch({ type: "moveLine", dir: 1 });
});
$("btn-stop").addEventListener("click", () => dispatch({ type: "stop" }));
$("btn-latest").addEventListener("click", () => dispatch({ type: "jumpLatest" }));
$("slower").addEventListener("click", () => dispatch({ type: "setSpeed", speed: state.speed - 0.1 }));
$("faster").addEventListener("click", () => dispatch({ type: "setSpeed", speed: state.speed + 0.1 }));
$("follow").addEventListener("change", (e) => dispatch({ type: "setFollow", on: e.target.checked }));
document.querySelectorAll('input[name="mode"]').forEach((r) =>
  r.addEventListener("change", () => dispatch({ type: "setMode", mode: r.value })));
$("voice").addEventListener("change", (e) => {
  voice = e.target.value;
  store.set("voice", voice);
  clearClipCache();
});
$("clear-cache").addEventListener("click", async () => {
  if (!confirm("Delete all saved audio?")) return;
  const r = await fetch("/api/cache/clear", { method: "POST", headers: { "x-cc-reader": "1" } });
  if (r.ok) renderStats(await r.json());
  clearClipCache();
});
$("turn-off").addEventListener("click", async () => {
  if (!confirm("Turn off cc-reader? The server and the voice stop and free their memory.\n\nIt stays off until you run `cc-reader on`, or reboot.")) return;
  await fetch("/api/off", { method: "POST", headers: { "x-cc-reader": "1" } }).catch(() => {});
});
$("toggle-logs").addEventListener("click", () => {
  $("logs").hidden = !$("logs").hidden;
  $("log-lines").textContent = logLines.join("\n");
});
$("start-btn").addEventListener("click", () => {
  $("start").hidden = true;
  dispatch({ type: "start" });
});

const KEYS = new Set([" ", "Escape", "ArrowUp", "ArrowDown", "-", "_", "+", "=", "f", "F", "l", "L", "[", "]"]);
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target.closest("input, select, textarea")) return;
  if (!KEYS.has(e.key)) return;
  if (!state.started && e.key === " ") { $("start-btn").click(); e.preventDefault(); return; }
  e.preventDefault();
  dispatch({ type: "key", key: e.key });
});

// ---- one tab is enough ------------------------------------------------------------------------------
// A tab opened by cc-reader itself (?auto) asks the other cc-reader tabs whether one is open. If one
// answers, the new tab closes itself. The open tab also reconnects at once: Chrome slows the timers of
// hidden tabs to about once a minute, but it still delivers these messages straight away.
const tabsChannel = "BroadcastChannel" in window ? new BroadcastChannel("cc-reader") : null;
let duplicate = false;
tabsChannel?.addEventListener("message", (e) => {
  if (e.data !== "anyone here?" || duplicate) return;
  tabsChannel.postMessage("here");
  if (!ws || ws.readyState === WebSocket.CLOSED) connect();
});

function startPage() {
  const auto = new URLSearchParams(location.search).has("auto");
  if (auto) history.replaceState(null, "", "/"); // reloading this tab later is a normal visit
  if (!auto || !tabsChannel) return connect();
  let answered = false;
  tabsChannel.addEventListener("message", (e) => { if (e.data === "here") answered = true; });
  tabsChannel.postMessage("anyone here?");
  setTimeout(() => {
    if (!answered) return connect();
    duplicate = true;
    window.close(); // allowed: this tab has a single history entry
    $("conn").textContent = "cc-reader is already open in another tab. You can close this one.";
  }, 700);
}

renderChrome();
startPage();

// Space on a focused button would also "click" it on keyup; the shortcut already handled it.
document.addEventListener("keyup", (e) => {
  if (e.key === " " && e.target.closest("button")) e.preventDefault();
});
