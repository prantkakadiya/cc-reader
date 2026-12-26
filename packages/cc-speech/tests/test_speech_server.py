"""The speech server's HTTP interface, with the fake engine and an injected clock."""

import base64
import io

import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from cc_speech.server import SpeechService, create_app
from cc_speech.speech import FakeEngine, Speech

PORT = 8766
BASE = f"http://127.0.0.1:{PORT}"


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class World:
    def __init__(self, tmp_path):
        self.clock = Clock()
        self.engine = FakeEngine()
        self.service = SpeechService(lambda log: Speech(self.engine, tmp_path / "cache", log=log),
                                     idle_seconds=600, clock=self.clock)
        self.client = TestClient(create_app(self.service, PORT, poll_interval=None), base_url=BASE)
        self.client.__enter__()

    def speak(self, **body):
        return self.client.post("/v1/speech", json=body)


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path)
    yield world
    world.client.__exit__(None, None, None)


# ---- who may use it ----------------------------------------------------------------------

def test_other_hosts_and_web_pages_are_refused(w):
    assert w.client.get("/v1/status", headers={"host": "evil.example"}).status_code == 403
    r = w.client.post("/v1/speech", json={"text": "Hi."}, headers={"origin": "http://evil.example"})
    assert r.status_code == 403 and w.engine.calls == []


def test_post_must_be_json(w):
    r = w.client.post("/v1/speech", content='{"text": "Hi."}', headers={"content-type": "text/plain"})
    assert r.status_code == 415 and w.engine.calls == []


def test_localhost_name_is_accepted(w):
    assert w.client.get("/v1/health", headers={"host": f"localhost:{PORT}"}).json()["service"] == "cc-speech"


# ---- speaking ------------------------------------------------------------------------------

def test_speech_returns_opus_and_one_timing_per_word(w):
    r = w.speak(text="Hello big world.", voice="am_adam")
    assert r.status_code == 200
    b = r.json()
    assert b["format"] == "opus" and b["voice"] == "am_adam" and b["mime"].startswith("audio/ogg")
    assert len(b["words"]) == 3 and b["duration"] > 0
    assert base64.b64decode(b["audio"])[:4] == b"OggS"


def test_wav_format_is_plain_pcm_of_the_same_length(w):
    b = w.speak(text="Hello big world.", format="wav").json()
    data, sr = sf.read(io.BytesIO(base64.b64decode(b["audio"])))
    assert b["mime"] == "audio/wav" and sr == 24000
    assert abs(len(data) / sr - b["duration"]) < 0.05


def test_no_voice_means_the_default_voice(w):
    assert w.speak(text="Hi.").json()["voice"] == "af_heart"
    assert w.engine.calls == [("Hi.", "af_heart")]


def test_same_text_and_voice_is_generated_once(w):
    w.speak(text="Say it once.")
    w.speak(text="Say it once.", format="wav")
    assert len(w.engine.calls) == 1


@pytest.mark.parametrize("body,status", [
    ({"text": "  "}, 400),
    ({"text": "Hi.", "voice": "nope"}, 400),
    ({"text": "Hi.", "format": "mp3"}, 400),
    ({"text": "x" * 5001}, 413),
])
def test_bad_requests_are_refused_without_generating(w, body, status):
    assert w.speak(**body).status_code == status
    assert w.engine.calls == []


def test_voices_status_and_clearing_the_cache(w):
    assert "am_adam" in w.client.get("/v1/voices").json()["voices"]
    w.speak(text="Cache me.")
    st = w.client.get("/v1/status").json()
    assert st["ready"] and st["device"] == "fake" and st["cacheBytes"] > 0
    st = w.client.post("/v1/cache/clear", json={}).json()
    assert st["cacheBytes"] == 0


def test_log_is_read_in_pieces_and_kept_in_memory(w, tmp_path):
    w.speak(text="Cache me.")
    w.client.post("/v1/cache/clear", json={})
    first = w.client.get("/v1/logs").json()
    assert any("Cache cleared" in ln for ln in first["lines"])
    w.service.log("Something new")
    later = w.client.get(f"/v1/logs?since={first['next']}").json()
    assert later["lines"][-1].endswith("Something new") and len(later["lines"]) == 1
    assert later["boot"] == first["boot"]
    assert not list(tmp_path.rglob("*.log"))


# ---- stopping --------------------------------------------------------------------------------

def test_stops_after_idle_minutes_without_speech_requests(w):
    w.speak(text="Hi.")
    w.clock.t += 599
    w.client.get("/v1/status")  # reading status is not using it
    w.service.check_idle()
    assert not w.service.stop_requested
    w.clock.t += 2
    w.service.check_idle()
    assert w.service.stop_requested


def test_a_request_resets_the_idle_timer(w):
    w.clock.t += 500
    w.speak(text="Still here.")
    w.clock.t += 500
    w.service.check_idle()
    assert not w.service.stop_requested


def test_failed_speech_does_not_keep_it_running(w):
    w.speak(text="Hi.")
    w.clock.t += 500
    assert w.speak(text="Hi.", voice="nope").status_code == 400
    w.clock.t += 101
    w.service.check_idle()
    assert w.service.stop_requested


def test_a_broken_graphics_card_answers_503_and_stops_for_a_fresh_start(w):
    w.engine.broken = "CUDA error: an illegal memory access"
    r = w.speak(text="Hi.")
    assert r.status_code == 503 and "illegal memory access" in r.json()["detail"]
    assert w.service.stop_requested
    assert any("Graphics card failed" in ln for ln in w.client.get("/v1/logs").json()["lines"])


def test_a_voice_that_failed_to_load_says_why(tmp_path):
    def no_gpu(log):
        raise RuntimeError("no NVIDIA GPU with CUDA found: cc-speech needs one")
    svc = SpeechService(no_gpu, idle_seconds=600)
    with TestClient(create_app(svc, PORT, poll_interval=None), base_url=BASE) as c:
        r = c.post("/v1/speech", json={"text": "Hi."})
        assert r.status_code == 503 and "no NVIDIA GPU" in r.json()["detail"]
        st = c.get("/v1/status").json()
        assert st["device"] == "error" and not st["ready"] and "no NVIDIA GPU" in st["reason"]


def test_idle_zero_means_never_stop(tmp_path):
    svc = SpeechService(lambda log: Speech(FakeEngine(), tmp_path, log=log), idle_seconds=0)
    svc.clock = lambda: 10**9
    svc.check_idle()
    assert not svc.stop_requested


def test_stop_request_ends_the_server(w):
    assert w.client.post("/v1/stop", json={}).json() == {"stopping": True}
    assert w.service.stop_requested
