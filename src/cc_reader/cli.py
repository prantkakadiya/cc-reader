"""Command line: ``cc-reader [serve|hook EVENT|install-hooks|uninstall-hooks]``."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config

HOOK_EVENTS = {  # Claude Code hook event -> our event
    "SessionStart": "start",
    "UserPromptSubmit": "prompt",
    "SessionEnd": "end",
    "Notification": "permission",
}


# ---- serve ---------------------------------------------------------------------------
def serve(background: bool, open_browser: bool) -> None:
    import uvicorn

    from cc_speech.client import SpeechClient

    from .registry import Registry
    from .server import Core, create_app, desktop_notify

    s = config.load()
    config.set_off(s, False)  # starting it by hand means you want it on
    # the voice is a separate server other apps can use too; it is started here if not running (ADR 0005)
    speech = SpeechClient(s.speech_url or None)
    core = Core(s.port, speech, Registry(grace_seconds=s.shutdown_grace_seconds),
                notify=desktop_notify, default_voice=s.voice,
                mark_off=lambda: config.set_off(s, True))
    if not background:
        orig = core.log

        def log_and_print(msg: str) -> None:
            orig(msg)
            print(core.logs[-1], flush=True)
        core.log = log_and_print  # type: ignore[method-assign]

    server: uvicorn.Server | None = None

    def stop() -> None:
        if server:
            server.should_exit = True

    app = create_app(core, on_shutdown=stop)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=s.port, log_level="warning",
                                           access_log=False, ws="websockets"))
    core.log(f"cc-reader listening on {s.base_url}")
    if open_browser:
        _open_url(s.base_url + "/?auto")  # ?auto: the tab closes itself if one is already open
    server.run()


# ---- hook ------------------------------------------------------------------------------
def _post(url: str, body: dict, timeout: float = 1.0) -> dict | None:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", "x-cc-reader": "1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _healthy(base: str) -> bool:
    try:
        with urllib.request.urlopen(base + "/api/health", timeout=0.5) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _claude_pid() -> int | None:
    """Walk up from this hook process to the Claude Code process that ran it."""
    pid = os.getppid()
    for _ in range(6):
        try:
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
            stat = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            return None
        if comm == "claude" or comm.startswith("claude"):
            return pid
        ppid = int(stat.rsplit(")", 1)[1].split()[1])
        if ppid <= 1:
            break
        pid = ppid
    return None


def _spawn_server() -> None:
    subprocess.Popen(
        [sys.executable, "-m", "cc_reader", "serve", "--background"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True, cwd=str(Path.home()),
    )


def _open_url(url: str) -> None:
    opener = shutil.which("xdg-open")
    if opener:
        subprocess.Popen([opener, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def hook_event(data: dict, event_arg: str | None = None) -> dict | None:
    """What a Claude Code hook payload means to cc-reader, or None if it means nothing.

    The one place that reads Claude Code's hook format. Notifications count only when they
    are Permission alerts: ``notification_type`` says so, or (older versions) the message does.
    """
    if not isinstance(data, dict):
        return None
    event = event_arg or HOOK_EVENTS.get(str(data.get("hook_event_name", "")))
    if event not in HOOK_EVENTS.values() or not data.get("session_id"):
        return None
    if event == "permission":
        ntype = data.get("notification_type")
        if ntype and ntype != "permission_prompt":
            return None
        if not ntype and "permission" not in str(data.get("message", "")).lower():
            return None
    return {
        "event": event,
        "session_id": str(data["session_id"]),
        "transcript_path": data.get("transcript_path"),
        "cwd": data.get("cwd"),
        "message": data.get("message"),
    }


def hook(event_arg: str | None) -> int:
    """Never prints, never fails: Claude Code must not be slowed or disturbed."""
    try:
        body = hook_event(json.loads(sys.stdin.read() or "{}"), event_arg)
    except ValueError:
        return 0
    if body is None:
        return 0
    s = config.load()
    if config.is_off(s):
        return 0
    event = body["event"]
    body["pid"] = _claude_pid()
    url = s.base_url + "/api/hook"
    res = _post(url, body)
    if res is None and event in ("start", "prompt"):
        _spawn_server()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not _healthy(s.base_url):
            time.sleep(0.1)
        res = _post(url, body)
    if res and res.get("openBrowser"):
        _open_url(s.base_url + "/?auto")  # ?auto: the tab closes itself if one is already open
    return 0


# ---- off / on ------------------------------------------------------------------------------
def _stop_speech(s: config.Settings) -> bool:
    from cc_speech.client import SpeechClient
    return SpeechClient(s.speech_url or None).stop()


def turn_off() -> int:
    s = config.load()
    config.set_off(s, True)
    if _post(s.base_url + "/api/off", {}, timeout=3) is None:
        _stop_speech(s)
        print("cc-reader is off (it wasn't running). Run `cc-reader on` to turn it back on.")
        return 0
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and _healthy(s.base_url):
        time.sleep(0.2)
    _stop_speech(s)  # the page's server already asked it; this covers a speech server that was slow to go
    print("cc-reader is off: the server and the voice have stopped, freeing their memory.\n"
          "Run `cc-reader on` to turn it back on. A reboot also turns it on.")
    return 0


def turn_on() -> int:
    s = config.load()
    was_off = config.is_off(s)
    config.set_off(s, False)
    print(("cc-reader is on" if was_off else "cc-reader was already on")
          + ". It starts with your next prompt in Claude Code.")
    return 0


# ---- installing hooks into Claude Code settings --------------------------------------------
def _settings_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")).expanduser() / "settings.json"


def _hook_command() -> str:
    exe = Path(sys.executable).with_name("cc-reader")
    return f'"{exe}" hook' if exe.exists() else f'"{sys.executable}" -m cc_reader hook'


def _is_ours(entry: dict) -> bool:
    return any("cc-reader" in h.get("command", "") or "cc_reader" in h.get("command", "")
               for h in entry.get("hooks", []))


def install_hooks(remove: bool = False) -> int:
    path = _settings_path()
    settings = json.loads(path.read_text()) if path.exists() else {}
    if path.exists():
        backup = path.with_name(f"settings.json.bak-cc-reader-{int(time.time())}")
        shutil.copy2(path, backup)
        print(f"Backed up {path} -> {backup.name}")
    hooks = settings.setdefault("hooks", {})
    cmd = _hook_command()
    for ev, ours in HOOK_EVENTS.items():
        entries = [e for e in hooks.get(ev, []) if not _is_ours(e)]
        if not remove:
            # no matcher: the hook itself keeps only permission notifications
            entries.append({"hooks": [{"type": "command", "command": f"{cmd} {ours}", "timeout": 10}]})
        if entries:
            hooks[ev] = entries
        else:
            hooks.pop(ev, None)
    if not hooks:
        settings.pop("hooks", None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n")
    print(("Removed" if remove else "Installed") + f" cc-reader hooks in {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cc-reader", description="Read Claude Code output aloud.")
    sub = p.add_subparsers(dest="cmd")
    sp = sub.add_parser("serve", help="run the server in the foreground (default)")
    sp.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    sp.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    hp = sub.add_parser("hook", help="called by Claude Code hooks (reads JSON on stdin)")
    hp.add_argument("event", nargs="?", choices=sorted(set(HOOK_EVENTS.values())))
    sub.add_parser("off", help="stop cc-reader and keep it off until `cc-reader on` (or a reboot)")
    sub.add_parser("on", help="turn cc-reader back on; it starts with your next prompt")
    sub.add_parser("install-hooks", help="add cc-reader hooks to your Claude Code settings")
    sub.add_parser("uninstall-hooks", help="remove cc-reader hooks from your Claude Code settings")
    a = p.parse_args(argv)
    if a.cmd == "hook":
        return hook(a.event)
    if a.cmd == "off":
        return turn_off()
    if a.cmd == "on":
        return turn_on()
    if a.cmd == "install-hooks":
        return install_hooks()
    if a.cmd == "uninstall-hooks":
        return install_hooks(remove=True)
    background = getattr(a, "background", False)
    serve(background=background, open_browser=not background and not getattr(a, "no_browser", False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
