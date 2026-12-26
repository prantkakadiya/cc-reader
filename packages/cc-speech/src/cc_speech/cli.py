"""Command line: ``cc-speech [serve|start|stop|status|say]``."""

from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

from .config import Settings


def _settings(a: argparse.Namespace) -> Settings:
    s = Settings()
    for name in ("port", "voice", "idle_minutes", "cache_max_mb", "cache_max_days"):
        if getattr(a, name, None) is not None:
            setattr(s, name, getattr(a, name))
    if getattr(a, "cache_dir", None):
        s.cache_dir = Path(a.cache_dir).expanduser()
    return s


def _server_args(a: argparse.Namespace) -> list[str]:
    """The options a background server started by ``start`` should get."""
    out = []
    for name in ("voice", "idle_minutes", "cache_dir", "cache_max_mb", "cache_max_days"):
        v = getattr(a, name, None)
        if v is not None:
            out += [f"--{name.replace('_', '-')}", str(v)]
    return out


# ---- serve -------------------------------------------------------------------------------
def serve(s: Settings, background: bool) -> int:
    # Take the port before anything heavy happens: if another speech server already has it,
    # leave at once instead of loading a second copy of the model.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", s.port))
    except OSError:
        sock.close()
        if not background:
            print(f"Port {s.port} is in use: a speech server is probably running already.", file=sys.stderr)
        return 1

    import uvicorn

    from .server import SpeechService, create_app
    from .speech import Speech

    def speech_factory(log):
        from .kokoro_engine import KokoroEngine  # PyTorch loads here, on the GPU only (ADR 0006)
        return Speech(KokoroEngine(log=log), s.cache_dir, s.cache_max_mb, s.cache_max_days, log=log)

    service = SpeechService(speech_factory, default_voice=s.voice, idle_seconds=s.idle_minutes * 60,
                            echo=None if background else (lambda line: print(line, flush=True)))
    server: uvicorn.Server | None = None

    def stop() -> None:
        if server:
            server.should_exit = True

    app = create_app(service, s.port, on_shutdown=stop)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    idle = f"stops after {s.idle_minutes:g} idle minutes" if s.idle_minutes else "never stops by itself"
    service.log(f"cc-speech listening on {s.base_url} ({idle})")
    server.run(sockets=[sock])
    return 0


# ---- the other commands -------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cc-speech",
                                description="Local text-to-speech server: send text, get audio with word timings.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--port", type=int, help="default 8766, or $CC_SPEECH_PORT")
    server_opts = argparse.ArgumentParser(add_help=False)
    server_opts.add_argument("--voice", help="Voice used when a request names none (default af_heart)")
    server_opts.add_argument("--idle-minutes", type=float, help="stop after this long unused; 0 = never (default 10)")
    server_opts.add_argument("--cache-dir", help="where Clips are cached (default ~/.cache/cc-speech)")
    server_opts.add_argument("--cache-max-mb", type=float, help="cache size cap (default 500)")
    server_opts.add_argument("--cache-max-days", type=float, help="cache age limit (default 14)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("serve", parents=[common, server_opts], help="run the server in the foreground")
    sp.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("start", parents=[common, server_opts],
                   help="start the server in the background if it isn't running, then return")
    sub.add_parser("stop", parents=[common], help="stop the server and free its memory")
    sub.add_parser("status", parents=[common], help="print the server's status as JSON")
    say = sub.add_parser("say", parents=[common], help="speak TEXT into an audio file (starts the server if needed)")
    say.add_argument("text")
    say.add_argument("-o", "--out", required=True, help="output file; .wav, or .ogg/.opus for Opus")
    say.add_argument("--voice", help="Voice to speak in")
    say.add_argument("--words", action="store_true", help="also print the word timings as JSON")
    a = p.parse_args(argv)
    s = _settings(a)

    if a.cmd == "serve":
        return serve(s, a.background)

    from .client import SpeechClient, SpeechError

    client = SpeechClient(s.base_url, start_args=_server_args(a) if a.cmd == "start" else [])
    if a.cmd == "start":
        if client.ensure_running():
            print(f"cc-speech is running at {s.base_url}")
            return 0
        print(f"cc-speech did not start on {s.base_url}", file=sys.stderr)
        return 1
    if a.cmd == "stop":
        print("cc-speech stopped" if client.stop() else "cc-speech wasn't running")
        return 0
    if a.cmd == "status":
        st = client.status()
        print(json.dumps(st, indent=2) if st else "cc-speech isn't running")
        return 0 if st else 1
    if a.cmd == "say":
        fmt = "wav" if a.out.lower().endswith(".wav") else "opus"
        try:
            r = client.speak(a.text, a.voice, fmt)
        except SpeechError as e:
            print(f"cc-speech: {e}", file=sys.stderr)
            return 1
        Path(a.out).write_bytes(r.audio)
        if a.words:
            print(json.dumps({"words": r.words, "duration": r.duration}))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
