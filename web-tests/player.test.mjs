// Seam 3: Player logic, through step(). Run: node --test web-tests/
import { test } from "node:test";
import assert from "node:assert/strict";
import { initialState, step, hasUnheard } from "../src/cc_reader/web/player.js";

const P = (id) => ({ id, auto: true, table: null });            // prose Line
const T = (id, table) => ({ id, auto: false, table });          // table row
const N = (id) => ({ id, auto: false, table: null });           // non-playable (not used as Line normally)

function run(state, ...events) {
  let cmds = [];
  for (const ev of events) {
    let c;
    [state, c] = step(state, ev);
    cmds = cmds.concat(c);
  }
  return [state, cmds];
}
const plays = (cmds) => cmds.filter((c) => c.type === "play").map((c) => c.lineId);
const views = (cmds) => cmds.filter((c) => c.type === "view").map((c) => c.doc);

function twoSessions() {
  return run(initialState(),
    { type: "sessions", sessions: ["A", "B"] },
    { type: "docLines", doc: "s:A", initial: true, lines: [P("a1")] },
    { type: "docLines", doc: "s:B", initial: true, lines: [P("b1")] },
    { type: "start" });
}

test("history is never auto-read", () => {
  const [, cmds] = twoSessions();
  assert.deepEqual(plays(cmds), []);
});

test("new output plays live and continues line by line", () => {
  let [s] = twoSessions();
  let c;
  [s, c] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2"), P("a3")] });
  assert.deepEqual(plays(c), ["a2"]);
  assert.deepEqual(c.find((x) => x.type === "prefetch").lineIds, ["a3"]);
  [s, c] = run(s, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["a3"]);
  [s, c] = run(s, { type: "clipEnded" });
  assert.deepEqual(plays(c), []);
  assert.equal(s.playing, null);
});

test("entire mode follows into lines that arrive while playing", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2")] });
  [s, c] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2"), P("a3")] });
  assert.deepEqual(plays(c), []); // never interrupts
  [s, c] = run(s, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["a3"]);
});

test("output elsewhere switches after the current line, unread left behind", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2"), P("a3")] });
  [s, c] = run(s, { type: "sessions", sessions: ["B", "A"] },
    { type: "docLines", doc: "s:B", lines: [P("b1"), P("b2")] });
  assert.deepEqual(plays(c), []);
  [s, c] = run(s, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["b2"]);
  assert.deepEqual(views(c), ["s:B"]);
  assert.equal(hasUnheard(s, "s:A"), true);
  // when B is done, live playback goes back for A's unread line
  [s, c] = run(s, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["a3"]);
});

test("chosen playback is never moved by new output", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "docLines", doc: "s:A", initial: true, lines: [P("a1"), P("a2"), P("a3")] });
  [s, c] = run(s, { type: "clickLine", doc: "s:A", lineId: "a1" });
  assert.deepEqual(plays(c), ["a1"]);
  [s, c] = run(s, { type: "docLines", doc: "s:B", lines: [P("b1"), P("b2")] });
  assert.deepEqual(plays(c), []);
  [s, c] = run(s, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["a2"]);
  [s, c] = run(s, { type: "clipEnded" }, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["a3", "b2"]); // chosen ended -> live resumes
});

test("one-line mode stops after the clicked line", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "setMode", mode: "one" },
    { type: "docLines", doc: "s:A", initial: true, lines: [P("a1"), P("a2")] });
  [s, c] = run(s, { type: "clickLine", doc: "s:A", lineId: "a1" }, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["a1"]);
  assert.equal(s.playing, null);
});

test("clicking a word starts from that word and cuts off current speech", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2")] });
  [s, c] = run(s, { type: "clickLine", doc: "s:A", lineId: "a1", word: 3 });
  assert.equal(c[0].type, "stopAudio");
  assert.deepEqual(c.find((x) => x.type === "play"), { type: "play", doc: "s:A", lineId: "a1", fromWord: 3 });
});

test("follow off: new lines are shown but silent; turning it on plays them", () => {
  let [s] = twoSessions();
  let c;
  [s, c] = run(s, { type: "setFollow", on: false },
    { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2")] });
  assert.deepEqual(plays(c), []);
  [s, c] = run(s, { type: "setFollow", on: true });
  assert.deepEqual(plays(c), ["a2"]);
});

test("nothing plays before Start", () => {
  let [s] = run(initialState(), { type: "sessions", sessions: ["A"] },
    { type: "docLines", doc: "s:A", initial: true, lines: [] });
  let c;
  [s, c] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1")] });
  assert.deepEqual(plays(c), []);
});

test("code and tables are skipped by automatic reading", () => {
  let [s] = twoSessions();
  let c;
  [s, c] = run(s, { type: "docLines", doc: "s:A",
    lines: [P("a1"), T("r1", "tb"), T("r2", "tb"), P("a2")] });
  assert.deepEqual(plays(c), ["a2"]);
});

test("Read table reads the whole table then stops", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "docLines", doc: "s:A", initial: true,
    lines: [P("a1"), T("r1", "tb"), T("r2", "tb"), P("a2")] });
  [s, c] = run(s, { type: "readTable", doc: "s:A", blockId: "tb" },
    { type: "clipEnded" }, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["r1", "r2"]);
  assert.equal(s.playing, null);
});

test("clicking a table row: one row in one-line mode, continues in entire mode", () => {
  let [s] = twoSessions();
  let c;
  const lines = [T("r1", "tb"), T("r2", "tb"), P("a2")];
  [s] = run(s, { type: "docLines", doc: "s:A", initial: true, lines });
  [s, c] = run(s, { type: "clickLine", doc: "s:A", lineId: "r1" }, { type: "clipEnded" }, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["r1", "r2", "a2"]);
  [s] = run(s, { type: "stop" }, { type: "setMode", mode: "one" });
  [s, c] = run(s, { type: "clickLine", doc: "s:A", lineId: "r1" }, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["r1"]);
});

test("stop silences and does not replay the backlog later", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2"), P("a3")] });
  [s, c] = run(s, { type: "stop" });
  assert.deepEqual(c, [{ type: "stopAudio" }]);
  [s, c] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2"), P("a3"), P("a4")] });
  assert.deepEqual(plays(c), ["a4"]);
});

test("jump to latest plays the newest block in the most recent session", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "setFollow", on: false },
    { type: "docLines", doc: "s:A", lines: [P("a1"), P("x:1.0"), P("x:2.0"), P("x:2.1")] },
    { type: "sessions", sessions: ["A", "B"] });
  [s, c] = run(s, { type: "jumpLatest" });
  assert.deepEqual(plays(c), ["x:2.0"]);
});

test("pause, resume and speed", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2")] });
  [s, c] = run(s, { type: "key", key: " " }, { type: "key", key: " " });
  assert.deepEqual(c.map((x) => x.type), ["pause", "resume"]);
  [s, c] = run(s, { type: "key", key: "+" }, { type: "key", key: "+" });
  assert.equal(s.speed, 1.2);
  for (let k = 0; k < 30; k++) [s] = run(s, { type: "key", key: "+" });
  assert.equal(s.speed, 2.5);
  for (let k = 0; k < 30; k++) [s] = run(s, { type: "key", key: "-" });
  assert.equal(s.speed, 0.5);
});

test("arrow keys move between lines as chosen playback", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "docLines", doc: "s:A", initial: true, lines: [P("a1"), P("a2"), P("a3")] },
    { type: "selectTab", doc: "s:A" });
  [s, c] = run(s, { type: "key", key: "ArrowDown" }, { type: "key", key: "ArrowDown" },
    { type: "key", key: "ArrowUp" });
  assert.deepEqual(plays(c), ["a1", "a2", "a1"]);
});

test("subagent run plays from its first line and follows its new lines", () => {
  let [s] = twoSessions();
  let c;
  [s, c] = run(s, { type: "openAgent", doc: "a:A:x" });
  assert.deepEqual(views(c), ["a:A:x"]);
  [s, c] = run(s, { type: "docLines", doc: "a:A:x", initial: true, lines: [P("g1"), P("g2")] },
    { type: "agentLoaded", doc: "a:A:x" });
  assert.deepEqual(plays(c), ["g1"]);
  [s, c] = run(s, { type: "clipEnded" }, { type: "clipEnded" });
  assert.deepEqual(plays(c), ["g2"]);
  [s, c] = run(s, { type: "docLines", doc: "a:A:x", lines: [P("g1"), P("g2"), P("g3")] });
  assert.deepEqual(plays(c), ["g3"]);
});

test("a closed session stops its playback and moves the view", () => {
  let [s] = twoSessions();
  let c;
  [s] = run(s, { type: "docLines", doc: "s:A", lines: [P("a1"), P("a2")] });
  [s, c] = run(s, { type: "sessions", sessions: ["B"] });
  assert.equal(c[0].type, "stopAudio");
  assert.deepEqual(views(c), ["s:B"]);
});

test("tabs cycle with [ and ]", () => {
  let [s] = twoSessions();
  let c;
  [s, c] = run(s, { type: "key", key: "]" });
  assert.deepEqual(views(c), ["s:B"]);
  [s, c] = run(s, { type: "key", key: "]" });
  assert.deepEqual(views(c), ["s:A"]);
});
