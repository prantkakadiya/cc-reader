"""The client against a real speech server on a free port (fake engine), over real HTTP."""

import socket
import threading
import time

import pytest
import uvicorn

from cc_speech.client import SpeechClient, SpeechError
from cc_speech.server import SpeechService, create_app
from cc_speech.speech import FakeEngine, Speech


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def running(tmp_path):
    port = free_port()
    engine = FakeEngine()
    service = SpeechService(lambda log: Speech(engine, tmp_path, log=log), idle_seconds=0)
    server = uvicorn.Server(uvicorn.Config(create_app(service, port, poll_interval=0.05,
                                                      on_shutdown=lambda: setattr(server, "should_exit", True)),
                                           host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    client = SpeechClient(f"http://127.0.0.1:{port}")
    deadline = time.monotonic() + 5
    while not client.health() and time.monotonic() < deadline:
        time.sleep(0.02)
    yield client, engine, t
    server.should_exit = True
    t.join(5)


def test_speak_returns_audio_and_word_timings(running):
    client, engine, _ = running
    r = client.speak("Hello big world.", "am_adam", format="wav")
    assert r.audio[:4] == b"RIFF" and r.format == "wav" and len(r.words) == 3
    assert engine.calls == [("Hello big world.", "am_adam")]


def test_server_errors_carry_their_status(running):
    client, _, _ = running
    with pytest.raises(SpeechError) as e:
        client.speak("Hi.", "nope")
    assert e.value.status == 400


def test_status_voices_and_stop(running):
    client, _, thread = running
    assert client.voices()["default"] == "af_heart"
    assert client.status()["ready"] is True
    assert client.stop() is True
    thread.join(5)
    assert not thread.is_alive()
    assert client.status() is None and client.stop() is False


def test_nothing_running_on_a_remote_url_is_not_started():
    client = SpeechClient("http://192.0.2.1:1", timeout=0.2)  # not ours to start
    assert client.ensure_running(wait=0.1) is False
    with pytest.raises(SpeechError) as e:
        client.speak("Hi.")
    assert e.value.status is None
