"""Client for the speech server. Standard library only, so importing it never loads PyTorch.

Interface
---------
``SpeechClient(url=None, start_args=(), autostart=True)``
``.speak(text, voice=None, format="opus") -> Spoken``   starts the server first if it isn't running.
``.voices() -> {"voices": [...], "default": str}``
``.status(timeout) -> dict | None``                     None when the server isn't running.
``.logs(since) -> {"lines", "next", "boot"} | None``
``.clear_cache() -> dict``                              starts the server first if it isn't running.
``.stop() -> bool``                                     False if it wasn't running.
``.ensure_running(wait) -> bool``                       start it in the background if needed.

With ``autostart`` false (it can be changed at any time) the client never starts a server.
Errors from the server raise ``SpeechError`` with its HTTP ``status`` (None when unreachable).
``MAX_TEXT`` is the longest text one ``speak`` accepts.
Starting runs ``python -m cc_speech serve --background`` with this interpreter, so it needs
cc-speech installed in the same environment; ``start_args`` are passed on (e.g. cache limits).
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .config import MAX_TEXT, default_port

__all__ = ["MAX_TEXT", "SpeechClient", "SpeechError", "Spoken"]


class SpeechError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Spoken:
    audio: bytes
    format: str
    mime: str
    voice: str
    words: list[list[float]]   # one [start, end] in seconds per whitespace-separated word
    duration: float


class SpeechClient:
    def __init__(self, url: str | None = None, start_args: list[str] | tuple[str, ...] = (),
                 timeout: float = 120.0, autostart: bool = True) -> None:
        self.url = (url or os.environ.get("CC_SPEECH_URL") or f"http://127.0.0.1:{default_port()}").rstrip("/")
        self.start_args = list(start_args)
        self.timeout = timeout
        self.autostart = autostart

    # ---- requests ------------------------------------------------------------------------
    def speak(self, text: str, voice: str | None = None, format: str = "opus") -> Spoken:
        body = {"text": text, "format": format, **({"voice": voice} if voice else {})}
        r = self._call_starting("POST", "/v1/speech", body)
        return Spoken(base64.b64decode(r["audio"]), r["format"], r["mime"], r["voice"],
                      r["words"], r["duration"])

    def voices(self) -> dict:
        return self._call_starting("GET", "/v1/voices")

    def status(self, timeout: float = 1.0) -> dict | None:
        return self._quiet("GET", "/v1/status", timeout=timeout)

    def logs(self, since: int = 0, timeout: float = 1.0) -> dict | None:
        return self._quiet("GET", f"/v1/logs?since={int(since)}", timeout=timeout)

    def clear_cache(self) -> dict:
        return self._call_starting("POST", "/v1/cache/clear", {})

    def stop(self, wait: float = 10.0) -> bool:
        if self._quiet("POST", "/v1/stop", {}, timeout=3) is None:
            return False
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline and self.health() is not None:
            time.sleep(0.2)
        return True

    # ---- running it ------------------------------------------------------------------------
    def health(self, timeout: float = 0.5) -> dict | None:
        h = self._quiet("GET", "/v1/health", timeout=timeout)
        return h if h and h.get("service") == "cc-speech" else None

    def ensure_running(self, wait: float = 10.0) -> bool:
        """True once a speech server answers; starts one in the background if none does."""
        if self.health():
            return True
        if not self.autostart:
            return False
        port = urllib.parse.urlsplit(self.url).port
        if urllib.parse.urlsplit(self.url).hostname not in ("127.0.0.1", "localhost") or not port:
            return False  # not ours to start
        subprocess.Popen(
            [sys.executable, "-m", "cc_speech", "serve", "--background", "--port", str(port), *self.start_args],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, cwd=str(Path.home()),
        )
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if self.health():
                return True
            time.sleep(0.1)
        return False

    # ---- plumbing ----------------------------------------------------------------------------
    def _call(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"content-type": "application/json"} if data is not None else {})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read() or b"{}")
                msg = detail.get("detail") or detail.get("error") or str(e)
            except ValueError:
                msg = str(e)
            raise SpeechError(str(msg), e.code) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise SpeechError(f"speech server not reachable at {self.url}: {e}") from None

    def _call_starting(self, method: str, path: str, body: dict | None = None) -> dict:
        """``_call``, but if nothing answers, start the server and try once more."""
        try:
            return self._call(method, path, body)
        except SpeechError as e:
            if e.status is not None or not self.ensure_running():
                raise
            return self._call(method, path, body)

    def _quiet(self, method: str, path: str, body: dict | None = None, timeout: float = 1.0) -> dict | None:
        try:
            return self._call(method, path, body, timeout=timeout)
        except SpeechError:
            return None
