"""Speech link: cc-reader's side of the Speech server (cc-speech, ADR 0005).

Interface
---------
``SpeechLink(port, default_voice, log, send)``
``.start()``                  in the background: start the Speech server if needed, learn its Voices.
``.voices -> list[str]``      empty until the Speech server has answered once.
``.default_voice``
``.speak(text, voice) -> Clip``  ``.audio`` (Ogg Opus), ``.words``, ``.duration``. Starts the Speech
                              server again if it stopped while idle. Raises ``SpeechError``: status
                              400/413 means the request was wrong, anything else means no voice.
``.stats() -> dict``          the last known status, for the page's badge.
``.refresh() -> dict``        ask the Speech server how it is and copy its new log lines into
                              cc-reader's log ("Voice: ..."). Blocks briefly: call it off the event loop.
``.clear_cache() -> dict``
``.close()``                  Turn off: stop the Speech server and never start it again.

Messages for the page go through ``send``: ``{"type": "voices"}`` when the Voice list changes and
``{"type": "stats"}`` once started. Text longer than the Speech server accepts is cut to fit.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Protocol

from cc_speech.client import MAX_TEXT, SpeechError


class SpeechPort(Protocol):
    """The Speech server as cc-reader reaches it.

    Adapters: ``cc_speech.client.SpeechClient`` (HTTP) and a fake in the tests. ``speak`` and
    ``clear_cache`` start the server if nothing answers and ``autostart`` is true.
    """

    autostart: bool

    def ensure_running(self) -> bool: ...
    def speak(self, text: str, voice: str | None = None) -> Any: ...
    def voices(self) -> dict: ...
    def status(self, timeout: float = 1.0) -> dict | None: ...
    def logs(self, since: int = 0, timeout: float = 1.0) -> dict | None: ...
    def clear_cache(self) -> dict: ...
    def stop(self, wait: float = 10.0) -> bool: ...


class SpeechLink:
    def __init__(self, port: SpeechPort, default_voice: str = "af_heart",
                 log: Callable[[str], None] = print, send: Callable[[dict], None] = lambda m: None) -> None:
        self.port = port
        self.default_voice = default_voice
        self.log = log
        self.send = send
        self.voices: list[str] = []
        self._starting = True
        self._up = False
        self._error: str | None = None
        self._log_pos: tuple[str | None, int] = (None, 0)  # (Speech server boot id, last line number read)
        self._lock = threading.Lock()
        self._stats: dict = {"device": "loading", "reason": "starting the speech server",
                             "cacheBytes": None, "gpuMemMb": None}

    # ---- starting ------------------------------------------------------------------------
    def start(self) -> None:
        threading.Thread(target=self._start, daemon=True, name="cc-reader-speech").start()

    def _start(self) -> None:
        try:
            if not self.port.ensure_running():
                raise SpeechError("it did not start")
            self._learn_voices()  # waits for the voice model to load
        except Exception as e:  # noqa: BLE001
            self._error = f"Speech server unavailable: {e}"
            self.log(self._error)
        finally:
            self._starting = False
        self.refresh()
        self.send({"type": "stats", "stats": self.stats()})

    def _learn_voices(self) -> None:
        voices = list(self.port.voices()["voices"])
        if voices != self.voices:
            self.voices = voices
            self.send({"type": "voices", "voices": voices})

    # ---- speaking ------------------------------------------------------------------------
    def speak(self, text: str, voice: str | None = None):
        voice = voice or self.default_voice
        if not text.strip():
            raise SpeechError("empty text", 400)
        if self.voices and voice not in self.voices:
            raise SpeechError(f"unknown voice {voice!r}", 400)
        return self.port.speak(text[:MAX_TEXT], voice)

    def clear_cache(self) -> dict:
        self.port.clear_cache()
        return self.refresh()

    # ---- how it is ---------------------------------------------------------------------------
    def stats(self) -> dict:
        return self._stats

    def refresh(self) -> dict:
        with self._lock:
            st = self.port.status()
            if st is None:
                if self._up:
                    self.log("Speech server stopped: it starts again with the next Line")
                self._up = False
                if not self._starting:
                    self._stats = {"device": "error" if self._error else "stopped",
                                   "cacheBytes": None, "gpuMemMb": None,
                                   "reason": self._error or "not running; it starts with the next Line"}
                return self._stats
            self._up, self._error = True, None
            self._stats = st
            self._copy_logs()
            if not self.voices and st.get("ready"):  # the first answer came too late: ask again now
                try:
                    self._learn_voices()
                except SpeechError:
                    pass
            return self._stats

    def _copy_logs(self) -> None:
        boot, seen = self._log_pos
        got = self.port.logs(seen)
        if got and got.get("boot") != boot:  # a new Speech server: read its log from the start
            got = self.port.logs(0)
        if got:
            for line in got.get("lines", []):
                self.log("Voice: " + line.split("  ", 1)[-1])  # drop its timestamp; ours is added
            self._log_pos = (got.get("boot"), int(got.get("next", 0)))

    # ---- turning off -----------------------------------------------------------------------
    def close(self) -> None:
        self.port.autostart = False  # a Line still on its way must not start it again
        self.port.stop()
