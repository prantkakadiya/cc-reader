"""Seam 1: the Server's HTTP/WebSocket interface, with a fake speech server,
an injected clock and process check, and hand-written Transcripts."""

import asyncio
import base64
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cc_reader.registry import Registry
from cc_reader.server import Core, create_app
from cc_speech.client import SpeechError

from transcripts import assistant_text, jsonl, tool_use, user

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = {"origin": BASE}
H = {"x-cc-reader": "1"}


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class FakeSpeech:
    """Stands in for the speech server (cc-speech) at the SpeechPort seam."""

    def __init__(self):
        self.autostart = True
        self.running = True
        self.starts = 0
        self.calls: list[tuple[str, str]] = []
        self.cache = 0
        self.stopped = False
        self.boot, self.lines = "b1", ["10:00:00  Model loaded on Test GPU (CUDA)"]
        self.voice_list = ["af_heart", "am_adam"]

    def ensure_running(self):
        if not self.running and self.autostart:
            self.running, self.starts = True, self.starts + 1
        return self.running

    def speak(self, text, voice=None):
        if not self.ensure_running():
            raise SpeechError("speech server not reachable")
        if voice not in ("af_heart", "am_adam"):
            raise SpeechError(f"unknown voice {voice!r}", 400)
        self.calls.append((text, voice))
        self.cache += 100
        return SimpleNamespace(audio=b"OggS fake", words=[[0.0, 0.1]] * len(text.split()), duration=1.0)

    def voices(self):
        return {"voices": list(self.voice_list), "default": "af_heart"}

    def status(self, timeout=1.0):
        if not self.running:
            return None
        return {"ready": True, "device": "fake", "deviceLabel": "test", "gpuMemMb": None,
                "cacheBytes": self.cache, "cacheMaxBytes": 1000}

    def logs(self, since=0, timeout=1.0):
        if not self.running:
            return None
        return {"lines": self.lines[since:], "next": len(self.lines), "boot": self.boot}

    def clear_cache(self):
        self.ensure_running()
        self.cache = 0
        return self.status()

    def stop(self, wait=10.0):
        was, self.running, self.stopped = self.running, False, True
        return was


class World:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.clock = Clock()
        self.alive: dict[int, bool] = {}
        self.speech = FakeSpeech()
        self.notes: list[tuple[str, str]] = []
        self.registry = Registry(is_alive=lambda pid: self.alive.get(pid, True), clock=self.clock,
                                 grace_seconds=60)
        self.core = Core(PORT, self.speech, self.registry, notify=lambda t, b: self.notes.append((t, b)),
                         mark_off=lambda: setattr(self, "marked_off", True))
        self.marked_off = False
        self.client = TestClient(create_app(self.core, poll_interval=None), base_url=BASE)
        self.client.__enter__()
        self.core.speech.voices = ["af_heart", "am_adam"]  # as SpeechLink.start would, without its thread
        self.projects = tmp_path / "projects" / "-proj"
        self.projects.mkdir(parents=True)

    def tick(self):
        self.client.portal.call(self.core.tick)

    def transcript(self, sid, *entries):
        p = self.projects / f"{sid}.jsonl"
        with p.open("a") as f:
            f.write(jsonl(*entries))
        return p

    def hook(self, event, sid, pid=None, **kw):
        body = {"event": event, "session_id": sid, "transcript_path": str(self.projects / f"{sid}.jsonl"),
                "cwd": f"/work/{sid}-project", "pid": pid, **kw}
        r = self.client.post("/api/hook", json=body, headers=H)
        assert r.status_code == 200, r.text
        return r.json()

    def ws(self):
        return self.client.websocket_connect(f"ws://127.0.0.1:{PORT}/ws", headers=ORIGIN)


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path)
    yield world
    world.client.__exit__(None, None, None)


def recv_until(ws, mtype, pred=lambda m: True, limit=30):
    for _ in range(limit):
        m = ws.receive_json()
        if m["type"] == mtype and pred(m):
            return m
    raise AssertionError(f"no {mtype} message")


def spoken(blocks):
    return [ln["spoken"] for b in blocks for ln in b["lines"]]


# ---- only this computer may talk to it ----------------------------------------------

def test_foreign_host_and_missing_header_are_rejected(w):
    assert w.client.get("/api/stats", headers={"host": "evil.example"}).status_code == 403
    assert w.client.post("/api/hook", json={}).status_code == 403  # no custom header


def test_websocket_from_another_origin_is_refused(w):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with w.client.websocket_connect(f"ws://127.0.0.1:{PORT}/ws", headers={"origin": "http://evil.example"}) as ws:
            ws.receive_json()


# ---- sessions ------------------------------------------------------------------------

def test_start_hook_registers_and_asks_to_open_browser_once(w):
    w.transcript("s1", user("hi"))
    assert w.hook("start", "s1")["openBrowser"] is True
    assert w.hook("start", "s2")["openBrowser"] is False  # asked recently
    with w.ws() as ws:
        hello = ws.receive_json()
        assert [s["project"] for s in hello["sessions"]] == ["s1-project", "s2-project"] or \
               {s["project"] for s in hello["sessions"]} == {"s1-project", "s2-project"}
        assert w.hook("start", "s3")["openBrowser"] is False  # a page is connected


def test_history_is_sent_once_as_initial_and_only_new_output_follows(w):
    w.transcript("s1", user("hi"), assistant_text("Old line."))
    w.hook("start", "s1")
    with w.ws() as ws:
        recv_until(ws, "hello")
        init = recv_until(ws, "blocks", lambda m: m.get("initial"))
        assert spoken(init["blocks"]) == ["Old line."]
        w.transcript("s1", assistant_text("New line. Another."))
        w.tick()
        new = recv_until(ws, "blocks")
        assert not new.get("initial")
        assert spoken(new["blocks"]) == ["New line.", "Another."]


def test_sessions_ordered_by_last_output(w):
    w.transcript("a", user("x"))
    w.transcript("b", user("y"))
    w.hook("start", "a")
    w.hook("start", "b")
    w.clock.t += 1
    w.transcript("b", assistant_text("B speaks."))
    w.tick()
    w.clock.t += 1
    w.transcript("a", assistant_text("A speaks."))
    with w.ws() as ws:
        recv_until(ws, "hello")
        w.tick()
        m = recv_until(ws, "sessions")
        assert [s["id"] for s in m["sessions"]] == ["a", "b"]


def test_dead_process_is_dropped_and_shutdown_after_grace(w):
    w.transcript("s1", user("x"))
    w.hook("start", "s1", pid=4242)
    w.tick()
    assert not w.core.shutdown_requested
    w.alive[4242] = False
    w.tick()
    assert w.registry.running() == []
    w.clock.t += 59
    w.tick()
    assert not w.core.shutdown_requested
    w.clock.t += 2
    w.tick()
    assert w.core.shutdown_requested


def test_an_open_page_keeps_it_running_so_the_next_session_finds_it(w):
    w.transcript("s1", user("x"))
    w.hook("start", "s1")
    with w.ws() as ws:
        recv_until(ws, "hello")
        w.hook("end", "s1")
        w.clock.t += 3600
        w.tick()
        assert not w.core.shutdown_requested
        w.transcript("s2", user("y"))
        assert w.hook("start", "s2")["openBrowser"] is False  # the page is still there
        w.hook("end", "s2")
    w.clock.t += 61
    w.tick()  # no page and no Sessions: now it goes
    assert w.core.shutdown_requested


def test_restart_within_grace_keeps_running(w):
    w.transcript("s1", user("x"))
    w.hook("start", "s1")
    w.hook("end", "s1")
    w.clock.t += 30
    w.hook("start", "s1b")
    w.clock.t += 100
    w.tick()
    assert not w.core.shutdown_requested


def test_end_hook_unregisters(w):
    w.transcript("s1", user("x"))
    w.hook("start", "s1")
    w.hook("end", "s1")
    assert w.client.get("/api/health").json()["ok"]
    assert w.registry.running() == []


def test_prompt_hook_registers_sessions_started_before_the_server(w):
    w.transcript("old", user("x"), assistant_text("Earlier."))
    w.hook("prompt", "old")
    assert [s.id for s in w.registry.running()] == ["old"]


# ---- permission alerts ----------------------------------------------------------------

def test_permission_alert_notifies_and_flags_tab_until_next_prompt(w):
    w.transcript("s1", user("x"))
    w.hook("start", "s1")
    with w.ws() as ws:
        recv_until(ws, "hello")
        w.hook("permission", "s1", message="Claude needs your permission to use Bash")
        alert = recv_until(ws, "alert")
        assert alert["message"] == "s1-project needs your permission"
        assert w.notes == [("cc-reader", "s1-project needs your permission")]
        sessions = recv_until(ws, "sessions")
        assert sessions["sessions"][0]["alert"]
        w.hook("prompt", "s1")
        sessions = recv_until(ws, "sessions")
        assert sessions["sessions"][0]["alert"] is None


# ---- clips, cache, stats, logs ----------------------------------------------------------

def test_clip_comes_from_the_speech_server_with_word_timings(w):
    r = w.client.post("/api/clip", json={"text": "Hello there world.", "voice": "am_adam"}, headers=H)
    assert r.status_code == 200
    body = r.json()
    assert len(body["words"]) == 3 and body["duration"] > 0
    assert base64.b64decode(body["audio"])[:4] == b"OggS"
    assert w.speech.calls == [("Hello there world.", "am_adam")]


def test_clip_without_voice_uses_the_default_voice(w):
    w.client.post("/api/clip", json={"text": "Hi."}, headers=H)
    assert w.speech.calls == [("Hi.", "af_heart")]


def test_unknown_voice_rejected(w):
    r = w.client.post("/api/clip", json={"text": "Hi.", "voice": "nope"}, headers=H)
    assert r.status_code == 400 and w.speech.calls == []


def test_idle_speech_server_is_shown_stopped_and_started_by_the_next_clip(w):
    w.core.speech.refresh()
    w.speech.running = False
    assert w.client.get("/api/stats").json()["device"] == "fake"  # not asked yet
    w.core.speech.refresh()
    assert w.client.get("/api/stats").json()["device"] == "stopped"
    assert any("Speech server stopped" in ln for ln in w.core.logs)
    r = w.client.post("/api/clip", json={"text": "Wake up.", "voice": "af_heart"}, headers=H)
    assert r.status_code == 200 and w.speech.starts == 1


def test_speech_server_failure_is_a_503_not_a_crash(w):
    def broken(text, voice=None):
        raise SpeechError("speech server not reachable")
    w.speech.speak = broken
    r = w.client.post("/api/clip", json={"text": "Hi.", "voice": "af_heart"}, headers=H)
    assert r.status_code == 503


def test_stats_and_clear_cache(w):
    w.client.post("/api/clip", json={"text": "Cache me.", "voice": "af_heart"}, headers=H)
    w.core.speech.refresh()
    s = w.client.get("/api/stats").json()
    assert s["cacheBytes"] > 0 and s["device"] == "fake"
    s = w.client.post("/api/cache/clear", headers=H).json()
    assert s["cacheBytes"] == 0


def test_speech_server_log_lines_appear_once_in_the_page_log(w):
    w.core.speech.refresh()
    w.core.speech.refresh()
    voice_lines = [ln for ln in w.core.logs if "Voice: " in ln]
    assert len(voice_lines) == 1 and voice_lines[0].endswith("Voice: Model loaded on Test GPU (CUDA)")
    w.speech.boot, w.speech.lines = "b2", ["10:05:00  Model loaded on GPU"]  # restarted
    w.core.speech.refresh()
    assert w.core.logs[-1].endswith("Voice: Model loaded on GPU")


def test_long_text_is_cut_to_what_the_speech_server_accepts(w):
    from cc_speech.client import MAX_TEXT
    w.client.post("/api/clip", json={"text": "word " * 2000}, headers=H)
    assert len(w.speech.calls[0][0]) == MAX_TEXT


def test_voices_are_learned_later_if_the_first_answer_failed(w):
    w.core.speech.voices = []
    w.speech.voice_list = ["af_heart", "bf_emma"]
    with w.ws() as ws:
        assert recv_until(ws, "hello")["voices"] == []
        w.core.speech.refresh()
        assert recv_until(ws, "voices")["voices"] == ["af_heart", "bf_emma"]


def test_logs_are_in_memory_and_sent_on_connect(w):
    w.transcript("s1", user("x"))
    w.hook("start", "s1")
    with w.ws() as ws:
        hello = ws.receive_json()
        assert any("Session started: s1-project" in ln for ln in hello["logs"])
    assert not list(w.tmp.rglob("*.log"))


# ---- subagents --------------------------------------------------------------------------

def test_subagents_listed_and_opened_live(w):
    w.transcript("s1", user("x"), tool_use("Agent", "t1", description="Find code", subagent_type="Explore"))
    w.hook("start", "s1")
    sub = w.projects / "s1" / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-abc.meta.json").write_text(json.dumps(
        {"agentType": "Explore", "description": "Find code", "toolUseId": "t1"}))
    (sub / "agent-abc.jsonl").write_text(jsonl(user("Find the code"), assistant_text("Looking now.")))
    with w.ws() as ws:
        recv_until(ws, "hello")
        w.tick()
        lst = recv_until(ws, "subagents", lambda m: m["agents"])
        assert lst["agents"] == [{"agentId": "abc", "agentType": "Explore",
                                  "description": "Find code", "status": "running",
                                  "toolUseId": "t1", "doc": "a:s1:abc"}]
        ws.send_json({"type": "view", "doc": lst["agents"][0]["doc"]})
        init = recv_until(ws, "blocks", lambda m: m["doc"] == "a:s1:abc")
        assert init["initial"] and spoken(init["blocks"]) == ["Looking now."]
        with (sub / "agent-abc.jsonl").open("a") as f:
            f.write(jsonl(assistant_text("Found it.")))
        (sub / "agent-abc.meta.json").write_text(json.dumps({"agentType": "Explore",
                                                             "description": "Find code", "finished": True}))
        w.tick()
        live = recv_until(ws, "blocks", lambda m: m["doc"] == "a:s1:abc")
        assert spoken(live["blocks"]) == ["Found it."]
        done = recv_until(ws, "subagents")
        assert done["agents"][0]["status"] == "done"


def make_agent(w, sid="s1", aid="abc"):
    w.transcript(sid, user("x"), tool_use("Agent", "t1", description="Find code", subagent_type="Explore"))
    w.hook("start", sid)
    sub = w.projects / sid / "subagents"
    sub.mkdir(parents=True, exist_ok=True)
    (sub / f"agent-{aid}.meta.json").write_text(json.dumps({"agentType": "Explore", "description": "Find code"}))
    (sub / f"agent-{aid}.jsonl").write_text(jsonl(user("Find the code"), assistant_text("Looking now.")))
    return sub / f"agent-{aid}.jsonl"


def test_going_back_to_the_session_stops_following_the_subagent_run(w):
    agent = make_agent(w)
    with w.ws() as ws:
        recv_until(ws, "hello")
        w.tick()
        recv_until(ws, "subagents", lambda m: m["agents"])
        ws.send_json({"type": "view", "doc": "a:s1:abc"})
        recv_until(ws, "blocks", lambda m: m["doc"] == "a:s1:abc")
        ws.send_json({"type": "view", "doc": "s:s1"})  # Back
        with agent.open("a") as f:
            f.write(jsonl(assistant_text("Not for you.")))
        w.client.portal.call(asyncio.sleep, 0.05)  # let the view message land
        w.tick()
        w.transcript("s1", assistant_text("Session speaks."))
        w.tick()
        m = recv_until(ws, "blocks", lambda m: not m.get("initial"))
        assert m["doc"] == "s:s1" and spoken(m["blocks"]) == ["Session speaks."]


class FakePage:
    def __init__(self):
        self.sent = []

    async def send_json(self, m):
        self.sent.append(m)


def test_only_doc_keys_the_server_sent_can_be_viewed(w):
    make_agent(w)
    w.tick()
    page = FakePage()
    for key in ("a:s1:../../etc", "a:s1:nope", "a:other:abc", "s:s1"):
        w.client.portal.call(w.core.view, page, key)
        assert w.core.viewing[page] is None
    assert page.sent == []
    w.client.portal.call(w.core.view, page, "a:s1:abc")
    assert w.core.viewing[page] == "a:s1:abc" and spoken(page.sent[0]["blocks"]) == ["Looking now."]


# ---- turning off ---------------------------------------------------------------------------------------
def test_turn_off_marks_off_tells_pages_stops_the_voice_and_shuts_down(w):
    with w.ws() as ws:
        recv_until(ws, "hello")
        r = w.client.post("/api/off", headers=H)
        assert r.status_code == 200
        recv_until(ws, "off")
    assert w.marked_off and w.core.shutdown_requested and w.speech.stopped


def test_turn_off_needs_the_page_header(w):
    assert w.client.post("/api/off").status_code == 403
    assert not w.marked_off and not w.core.shutdown_requested and not w.speech.stopped


def test_a_line_on_its_way_after_turn_off_does_not_start_the_voice_again(w):
    w.client.post("/api/off", headers=H)
    r = w.client.post("/api/clip", json={"text": "Too late."}, headers=H)
    assert r.status_code == 503 and w.speech.starts == 0 and not w.speech.running
