// Player logic: a pure state machine.  step(state, event) -> [state, commands]
//
// It owns every playback rule (GLOSSARY.md): One-line / Entire mode, Follow,
// Live vs Chosen playback, switching Sessions after the current Line, Jump to
// latest, skipping non-Readable Blocks, Read table, and playing Subagent runs.
// It never touches audio or the DOM; the page performs the commands it returns.
//
// Doc keys: "s:<session>" for a Session, "a:<session>:<agent>" for a Subagent run.
// A line given to the player: { id, auto: bool (Readable), table: blockId|null }
//
// Commands:
//   {type:"play", doc, lineId, fromWord}   {type:"stopAudio"}
//   {type:"pause"}  {type:"resume"}        {type:"rate", speed}
//   {type:"prefetch", doc, lineIds}        {type:"view", doc}

export const SPEED_MIN = 0.5;
export const SPEED_MAX = 2.5;
const PREFETCH = 3;

export function initialState(saved = {}) {
  return {
    started: false,
    docs: {},          // key -> { lines: [], index: {id: i}, heard: -1 }
    sessions: [],      // ids, most recent output first
    view: null,
    mode: saved.mode === "one" ? "one" : "entire",
    follow: saved.follow !== false,
    speed: clampSpeed(saved.speed ?? 1),
    playing: null,     // { doc, i, kind: "live"|"chosen", scope: null|"one"|{table}, paused }
    pendingSwitch: null,
  };
}

export const isSession = (doc) => typeof doc === "string" && doc.startsWith("s:");
export const sessionOf = (doc) => (doc ? doc.split(":")[1] : null);

function clampSpeed(x) {
  return Math.round(Math.min(SPEED_MAX, Math.max(SPEED_MIN, x)) * 10) / 10;
}

function clone(s) {
  return { ...s, docs: { ...s.docs }, playing: s.playing && { ...s.playing } };
}

// ---- queries the page can use ----------------------------------------------------
export function lastAuto(d) {
  for (let i = d.lines.length - 1; i >= 0; i--) if (d.lines[i].auto) return i;
  return -1;
}

export function hasUnheard(s, doc) {
  const d = s.docs[doc];
  if (!d) return false;
  const p = s.playing;
  const playingHere = p && p.doc === doc;
  return lastAuto(d) > d.heard && !(playingHere && p.kind === "live");
}

export function currentLine(s) {
  const p = s.playing;
  if (!p) return null;
  const d = s.docs[p.doc];
  return d ? { doc: p.doc, lineId: d.lines[p.i]?.id, paused: p.paused } : null;
}

// ---- internals -------------------------------------------------------------------
function nextIndex(d, i, scope) {
  const from = d.lines[i];
  for (let j = i + 1; j < d.lines.length; j++) {
    const L = d.lines[j];
    if (scope && scope.table) return L.table === scope.table ? j : -1;
    if (from && from.table && L.table === from.table) return j; // continue through a table row by row
    if (L.auto) return j;
  }
  return -1;
}

function firstUnheard(d) {
  for (let j = d.heard + 1; j < d.lines.length; j++) if (d.lines[j].auto) return j;
  return -1;
}

function prefetchCmd(s, doc, i, scope) {
  const d = s.docs[doc];
  const ids = [];
  let j = i;
  for (let k = 0; k < PREFETCH; k++) {
    j = nextIndex(d, j, scope);
    if (j < 0) break;
    ids.push(d.lines[j].id);
  }
  return ids.length ? [{ type: "prefetch", doc, lineIds: ids }] : [];
}

function setHeard(s, doc, i) {
  const d = s.docs[doc];
  if (d && i > d.heard) s.docs[doc] = { ...d, heard: i };
}

function play(s, doc, i, { kind, scope = null, fromWord = 0 }) {
  const d = s.docs[doc];
  const cmds = [];
  if (s.view !== doc && kind === "live") {
    s.view = doc;
    cmds.push({ type: "view", doc });
  }
  // a Chosen playback that catches up with unheard output becomes Live
  if (kind === "chosen" && isSession(doc) && !scope && i > d.heard) kind = "live";
  setHeard(s, doc, i);
  s.playing = { doc, i, kind, scope, paused: false };
  cmds.push({ type: "play", doc, lineId: d.lines[i].id, fromWord });
  cmds.push(...prefetchCmd(s, doc, i, scope));
  return cmds;
}

function stopPlaying(s) {
  s.playing = null;
  s.pendingSwitch = null;
  return [{ type: "stopAudio" }];
}

// Start Live playback of the most recent Session with unheard output, if any.
function resumeLive(s) {
  if (!s.started || !s.follow || s.playing) return [];
  const order = s.sessions.map((id) => "s:" + id);
  for (const doc of order) {
    const d = s.docs[doc];
    if (!d) continue;
    const j = firstUnheard(d);
    if (j >= 0) return play(s, doc, j, { kind: "live" });
  }
  return [];
}

function afterLine(s) {
  const p = s.playing;
  const d = s.docs[p.doc];
  setHeard(s, p.doc, p.i);

  if (p.scope === "one") {
    s.playing = null;
    return resumeLive(s);
  }
  if (p.kind === "live" && s.pendingSwitch && s.pendingSwitch !== p.doc) {
    const target = s.pendingSwitch;
    s.pendingSwitch = null;
    s.playing = null;
    if (s.follow) {
      const j = firstUnheard(s.docs[target] || { lines: [], heard: 0 });
      if (j >= 0) return play(s, target, j, { kind: "live" });
    }
    return resumeLive(s);
  }
  if (p.kind === "live" && !s.follow) {
    s.playing = null;
    return [];
  }
  const j = nextIndex(d, p.i, p.scope);
  if (j >= 0) return play(s, p.doc, j, { kind: p.kind, scope: p.scope });
  // end of the Document (or table)
  s.playing = null;
  s.pendingSwitch = null;
  return resumeLive(s);
}

function chosen(s, doc, i, fromWord = 0, scope) {
  const cmds = s.playing ? [{ type: "stopAudio" }] : [];
  s.pendingSwitch = null;
  if (s.view !== doc) {
    s.view = doc;
    cmds.push({ type: "view", doc });
  }
  const sc = scope !== undefined ? scope : s.mode === "one" ? "one" : null;
  return cmds.concat(play(s, doc, i, { kind: "chosen", scope: sc, fromWord }));
}

function playableIndex(d, i, dir) {
  for (let j = i + dir; j >= 0 && j < d.lines.length; j += dir) {
    if (d.lines[j].auto || d.lines[j].table) return j;
  }
  return -1;
}

function jumpToLatest(s) {
  const cmds = s.playing ? stopPlaying(s) : [];
  // everything already arrived counts as heard, except the newest Block
  const latest = s.sessions.map((id) => "s:" + id).find((k) => s.docs[k] && lastAuto(s.docs[k]) >= 0);
  for (const k of Object.keys(s.docs)) {
    if (isSession(k)) s.docs[k] = { ...s.docs[k], heard: lastAuto(s.docs[k]) };
  }
  if (!latest) return cmds;
  const d = s.docs[latest];
  const last = lastAuto(d);
  const block = (id) => id.slice(0, id.lastIndexOf("."));
  let i = last;
  while (i > 0 && d.lines[i - 1].auto && block(d.lines[i - 1].id) === block(d.lines[last].id)) i--;
  s.docs[latest] = { ...d, heard: i - 1 };
  if (s.view !== latest) {
    s.view = latest;
    cmds.push({ type: "view", doc: latest });
  }
  return cmds.concat(play(s, latest, i, { kind: "live" }));
}

// ---- the step function -----------------------------------------------------------------
export function step(state, ev) {
  const s = clone(state);
  let cmds = [];
  const p = s.playing;

  switch (ev.type) {
    case "start":
      s.started = true;
      cmds = resumeLive(s);
      break;

    case "sessions": {
      s.sessions = ev.sessions.slice();
      const alive = new Set(ev.sessions);
      if (p && !alive.has(sessionOf(p.doc))) cmds.push(...stopPlaying(s));
      if (s.view && !alive.has(sessionOf(s.view))) {
        s.view = ev.sessions[0] ? "s:" + ev.sessions[0] : null;
        if (s.view) cmds.push({ type: "view", doc: s.view });
      }
      if (!s.view && ev.sessions[0]) {
        s.view = "s:" + ev.sessions[0];
        cmds.push({ type: "view", doc: s.view });
      }
      if (!s.playing) cmds.push(...resumeLive(s));
      break;
    }

    case "docLines": {
      const prev = s.docs[ev.doc];
      const index = {};
      ev.lines.forEach((l, i) => (index[l.id] = i));
      if (!prev || ev.initial) {
        // history is the baseline: shown, never auto-read
        s.docs[ev.doc] = { lines: ev.lines, index, heard: isSession(ev.doc) ? ev.lines.length - 1 : -1 };
        if (p && p.doc === ev.doc) {
          const i = index[prev?.lines[p.i]?.id];
          if (i === undefined) cmds.push(...stopPlaying(s));
          else s.playing.i = i;
        }
        break;
      }
      const known = prev.index;
      const added = ev.lines.some((l) => known[l.id] === undefined && l.auto);
      let heard = prev.heard;
      if (heard >= 0) {
        const heardId = prev.lines[heard]?.id;
        heard = heardId !== undefined && index[heardId] !== undefined ? index[heardId] : heard;
      }
      s.docs[ev.doc] = { lines: ev.lines, index, heard };
      if (p && p.doc === ev.doc) s.playing.i = index[prev.lines[p.i].id] ?? p.i;
      if (!added || !s.started) break;
      if (!s.playing) {
        if (isSession(ev.doc) || ev.doc === s.view) {
          if (!isSession(ev.doc)) {
            // a Subagent run being watched: continue into its new Lines
            const j = firstUnheard(s.docs[ev.doc]);
            if (s.follow && j >= 0) cmds = play(s, ev.doc, j, { kind: "chosen" });
          } else {
            cmds = resumeLive(s);
          }
        }
      } else if (s.playing.kind === "live" && s.playing.doc !== ev.doc && isSession(ev.doc)) {
        s.pendingSwitch = ev.doc;
      }
      break;
    }

    case "clipEnded":
    case "clipFailed":
      if (p) cmds = afterLine(s);
      break;

    case "clickLine": {
      const d = s.docs[ev.doc];
      const i = d?.index[ev.lineId];
      if (i === undefined) break;
      const L = d.lines[i];
      const scope = L.table && s.mode === "one" ? "one" : undefined;
      cmds = chosen(s, ev.doc, i, ev.word || 0, scope);
      break;
    }

    case "readTable": {
      const d = s.docs[ev.doc];
      const i = d?.lines.findIndex((l) => l.table === ev.blockId);
      if (i === undefined || i < 0) break;
      cmds = chosen(s, ev.doc, i, 0, { table: ev.blockId });
      break;
    }

    case "openAgent": {
      if (p) cmds.push(...stopPlaying(s));
      s.view = ev.doc;
      cmds.push({ type: "view", doc: ev.doc });
      const d = s.docs[ev.doc];
      if (d) {
        const j = nextIndex(d, -1, null);
        if (j >= 0) cmds.push(...play(s, ev.doc, j, { kind: "chosen" }));
      } else {
        s.awaitAgent = ev.doc; // play once its Lines arrive
      }
      break;
    }

    case "agentLoaded": {
      if (s.awaitAgent === ev.doc && s.view === ev.doc && !s.playing) {
        const d = s.docs[ev.doc];
        const j = d ? nextIndex(d, -1, null) : -1;
        if (j >= 0) cmds = play(s, ev.doc, j, { kind: "chosen" });
      }
      s.awaitAgent = null;
      break;
    }

    case "selectTab":
      if (s.view !== ev.doc) {
        s.view = ev.doc;
        cmds.push({ type: "view", doc: ev.doc });
      }
      break;

    case "setMode":
      s.mode = ev.mode === "one" ? "one" : "entire";
      break;

    case "setFollow":
      s.follow = !!ev.on;
      if (s.follow) cmds = resumeLive(s);
      break;

    case "setSpeed":
      s.speed = clampSpeed(ev.speed);
      cmds = [{ type: "rate", speed: s.speed }];
      break;

    case "togglePause":
      if (!p) break;
      cmds = [{ type: p.paused ? "resume" : "pause" }];
      s.playing = { ...p, paused: !p.paused };
      break;

    case "stop":
      if (p) cmds = stopPlaying(s);
      // Stop means "I'm done with what's here": nothing already arrived auto-plays later
      for (const k of Object.keys(s.docs)) {
        if (isSession(k)) s.docs[k] = { ...s.docs[k], heard: Math.max(s.docs[k].heard, lastAuto(s.docs[k])) };
      }
      break;

    case "moveLine": {
      const doc = p ? p.doc : s.view;
      const d = s.docs[doc];
      if (!d) break;
      const from = p ? p.i : ev.dir > 0 ? -1 : d.lines.length;
      const j = playableIndex(d, from, ev.dir);
      if (j >= 0) cmds = chosen(s, doc, j);
      break;
    }

    case "jumpLatest":
      cmds = jumpToLatest(s);
      break;

    case "cycleTab": {
      if (!s.sessions.length) break;
      const keys = s.sessions.map((id) => "s:" + id);
      const cur = keys.indexOf("s:" + sessionOf(s.view));
      const next = keys[(cur + ev.dir + keys.length) % keys.length];
      if (next !== s.view) {
        s.view = next;
        cmds.push({ type: "view", doc: next });
      }
      break;
    }

    case "key":
      return step(state, keyEvent(state, ev.key));
  }
  return [s, cmds];
}

export function keyEvent(s, key) {
  switch (key) {
    case " ": return { type: "togglePause" };
    case "Escape": return { type: "stop" };
    case "ArrowUp": return { type: "moveLine", dir: -1 };
    case "ArrowDown": return { type: "moveLine", dir: 1 };
    case "-": case "_": return { type: "setSpeed", speed: s.speed - 0.1 };
    case "+": case "=": return { type: "setSpeed", speed: s.speed + 0.1 };
    case "f": case "F": return { type: "setFollow", on: !s.follow };
    case "l": case "L": return { type: "jumpLatest" };
    case "[": return { type: "cycleTab", dir: -1 };
    case "]": return { type: "cycleTab", dir: 1 };
    default: return { type: "noop" };
  }
}
