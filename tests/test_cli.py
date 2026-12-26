"""cc-reader off / on: while off, the hooks do nothing, so Claude Code never starts the server."""

import io
import json

import pytest

from cc_reader import cli, config


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("CC_READER_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setenv("CC_READER_PORT", "1")  # nothing listens there
    calls = {"post": [], "spawn": 0, "speech_stops": 0}
    # never reach a real speech server on this machine
    monkeypatch.setattr(cli, "_stop_speech", lambda s: calls.__setitem__("speech_stops", calls["speech_stops"] + 1))
    monkeypatch.setattr(cli, "_post", lambda url, body, timeout=1.0: calls["post"].append((url, body)))
    monkeypatch.setattr(cli, "_spawn_server", lambda: calls.__setitem__("spawn", calls["spawn"] + 1))
    monkeypatch.setattr(cli, "_healthy", lambda base: True)  # a started server answers at once
    return calls


def run_hook(monkeypatch, event="UserPromptSubmit"):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
        {"hook_event_name": event, "session_id": "s1", "transcript_path": "/x/s1.jsonl", "cwd": "/x"})))
    return cli.hook(None)


def test_off_then_hooks_stay_silent(env, monkeypatch, capsys):
    assert cli.main(["off"]) == 0
    assert "off" in capsys.readouterr().out
    assert env["speech_stops"] == 1  # the voice is stopped too, even with cc-reader not running
    assert config.is_off(config.load())
    env["post"].clear()
    assert run_hook(monkeypatch) == 0
    assert env["post"] == [] and env["spawn"] == 0


def test_on_lets_the_next_prompt_start_it(env, monkeypatch, capsys):
    cli.main(["off"])
    assert cli.main(["on"]) == 0
    assert "cc-reader is on" in capsys.readouterr().out
    assert not config.is_off(config.load())
    run_hook(monkeypatch)
    assert env["post"] and env["spawn"] == 1  # server was down, so the hook starts it


def test_off_marker_lives_in_the_runtime_dir(env, tmp_path):
    config.set_off(config.load(), True)
    assert (tmp_path / "run" / "cc-reader" / "off").exists()
    config.set_off(config.load(), False)
    assert not (tmp_path / "run" / "cc-reader" / "off").exists()


# ---- what a hook payload means -------------------------------------------------------------------

def test_hook_events_are_read_from_claude_codes_payload():
    body = cli.hook_event({"hook_event_name": "SessionStart", "session_id": "s1",
                           "transcript_path": "/t/s1.jsonl", "cwd": "/w"})
    assert body == {"event": "start", "session_id": "s1", "transcript_path": "/t/s1.jsonl",
                    "cwd": "/w", "message": None}
    assert cli.hook_event({"session_id": "s1"}, "end")["event"] == "end"


@pytest.mark.parametrize("data", [
    {"hook_event_name": "Stop", "session_id": "s1"},            # not one of ours
    {"hook_event_name": "SessionStart"},                          # no Session
    {"hook_event_name": "Notification", "session_id": "s1", "notification_type": "idle_prompt",
     "message": "Claude needs your permission"},                  # the type wins over the words
    {"hook_event_name": "Notification", "session_id": "s1", "message": "Claude is waiting for your input"},
    ["not", "a", "dict"],
])
def test_payloads_that_mean_nothing_are_ignored(data):
    assert cli.hook_event(data) is None


@pytest.mark.parametrize("data", [
    {"hook_event_name": "Notification", "session_id": "s1", "notification_type": "permission_prompt",
     "message": "Claude needs your approval"},
    {"hook_event_name": "Notification", "session_id": "s1", "message": "Claude needs your permission to use Bash"},
])
def test_permission_alerts_are_kept(data):
    assert cli.hook_event(data)["event"] == "permission"


def test_settings_are_read_from_the_users_config_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("CC_READER_CONFIG", raising=False)
    monkeypatch.delenv("CC_READER_PORT", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "cc-reader").mkdir()
    (tmp_path / "cc-reader" / "config.toml").write_text('port = 9999\nvoice = "am_adam"\n')
    s = config.load()
    assert (s.port, s.voice) == (9999, "am_adam")
