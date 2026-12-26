"""Speech server: any app on this computer sends text and gets back a Clip (audio + word timings).

HTTP interface, bound to 127.0.0.1 only. All bodies are JSON.

``POST /v1/speech``  ``{"text", "voice"?, "format"?: "opus" | "wav"}``
                     -> ``{"audio": base64, "format", "mime", "voice", "words": [[start, end], ...], "duration"}``
                     One ``[start, end]`` (seconds) per whitespace-separated word of ``text``.
                     Waits while the voice model is still loading.
``GET  /v1/voices``  -> ``{"voices": [...], "default": "af_heart"}``
``GET  /v1/status``  -> ``{"ready", "device", "deviceLabel", "gpuMemMb", "cacheBytes", ...}``
``GET  /v1/logs?since=N``  -> ``{"lines": [...], "next": N, "boot": id}``  (memory only, ADR 0003)
``POST /v1/cache/clear``   -> status
``POST /v1/stop``          -> ends the server
``GET  /v1/health``        -> ``{"ok": true, "service": "cc-speech", "ready": bool}``

Who may call it: requests must name ``127.0.0.1:<port>`` or ``localhost:<port>`` as Host, must not
come from a web page (no ``Origin`` header), and POSTs must be ``Content-Type: application/json``.
Local programs pass all three without effort; websites open in a browser can't.

It stops by itself after ``idle_minutes`` without a speech that worked (status and log reads don't
count), which frees its memory and the graphics card. If the graphics card fails while speaking, it
answers 503 and stops at once, so the next request gets a fresh process. Any client starts it again.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import threading
import time
import uuid
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .config import MAX_TEXT
from .speech import EngineBroken, Speech

FORMATS = {"opus": "audio/ogg; codecs=opus", "wav": "audio/wav"}


class SpeechService:
    """Everything the routes need; testable without a network."""

    def __init__(self, speech_factory: Callable[[Callable[[str], None]], Speech], *,
                 default_voice: str = "af_heart", idle_seconds: float = 600,
                 clock: Callable[[], float] = time.monotonic, echo: Callable[[str], None] | None = None) -> None:
        self.default_voice = default_voice
        self.idle_seconds = idle_seconds
        self.clock = clock
        self.echo = echo
        self.boot = uuid.uuid4().hex[:8]
        self.stop_requested = False
        self._logs: collections.deque[tuple[int, str]] = collections.deque(maxlen=500)
        self._seq = 0
        self._log_lock = threading.Lock()
        self._last_use = clock()
        self._busy = 0
        self._busy_lock = threading.Lock()
        self._speech: Speech | None = None
        self._error: str | None = None
        self._ready = threading.Event()
        self._factory = speech_factory

    # ---- logging ----------------------------------------------------------------------
    def log(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')}  {msg}"
        with self._log_lock:
            self._seq += 1
            self._logs.append((self._seq, line))
        if self.echo:
            self.echo(line)

    def logs_since(self, since: int) -> dict:
        with self._log_lock:
            return {"lines": [ln for n, ln in self._logs if n > since], "next": self._seq, "boot": self.boot}

    # ---- the voice (loaded in the background so the server answers at once) -------------
    def start(self) -> None:
        def load():
            try:
                self._speech = self._factory(self.log)
            except Exception as e:  # noqa: BLE001
                self._error = f"{type(e).__name__}: {e}"
                self.log(f"Voice engine failed to load: {self._error}")
            finally:
                self._ready.set()
        threading.Thread(target=load, daemon=True, name="cc-speech-load").start()

    def speech(self) -> Speech:
        self._ready.wait()
        if not self._speech:
            raise HTTPException(503, self._error or "voice engine unavailable")
        return self._speech

    # ---- requests ------------------------------------------------------------------------
    def speak(self, text: str, voice: str | None, fmt: str) -> dict:
        voice = voice or self.default_voice
        if not text.strip():
            raise HTTPException(400, "empty text")
        if len(text) > MAX_TEXT:
            raise HTTPException(413, f"text longer than {MAX_TEXT} characters")
        if fmt not in FORMATS:
            raise HTTPException(400, f"format must be one of {sorted(FORMATS)}")
        with self._busy_lock:
            self._busy += 1
        try:
            sp = self.speech()
            if voice not in sp.voices():
                raise HTTPException(400, f"unknown voice {voice!r}")
            try:
                c = sp.clip(text, voice)
            except EngineBroken as e:
                self.log(f"Graphics card failed ({e}): stopping, the next request starts a fresh voice")
                self.stop_requested = True
                raise HTTPException(503, f"voice engine failed: {e}") from None
            audio = c.wav() if fmt == "wav" else c.audio
            with self._busy_lock:
                self._last_use = self.clock()  # only speech that worked keeps it running
        finally:
            with self._busy_lock:
                self._busy -= 1
        return {"audio": base64.b64encode(audio).decode(), "format": fmt, "mime": FORMATS[fmt],
                "voice": voice, "words": c.words, "duration": c.duration}

    def voices(self) -> dict:
        return {"voices": self.speech().voices(), "default": self.default_voice}

    def status(self) -> dict:
        base = {"ready": self._ready.is_set() and self._speech is not None,
                "idleStopSeconds": self.idle_seconds or None}
        if not self._ready.is_set():
            return {**base, "device": "loading", "reason": "loading voice model",
                    "cacheBytes": None, "gpuMemMb": None}
        if not self._speech:
            return {**base, "device": "error", "reason": self._error, "cacheBytes": None, "gpuMemMb": None}
        return {**base, **self._speech.stats()}

    def clear_cache(self) -> dict:
        self.speech().clear_cache()
        return self.status()

    # ---- stopping --------------------------------------------------------------------------
    def check_idle(self) -> None:
        with self._busy_lock:
            if self.stop_requested or not self.idle_seconds or self._busy:
                return
            idle = self.clock() - self._last_use
        if idle >= self.idle_seconds:
            self.log(f"No speech requests for {round(idle / 60)} minutes: stopping to free memory")
            self.stop_requested = True


def create_app(service: SpeechService, port: int, poll_interval: float | None = 1.0,
               on_shutdown: Callable[[], None] | None = None) -> FastAPI:
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    async def lifespan(app):
        service.start()
        task = None
        if poll_interval:
            async def watch():
                while True:
                    service.check_idle()
                    if service.stop_requested and on_shutdown:
                        on_shutdown()
                        return
                    await asyncio.sleep(poll_interval)
            task = asyncio.create_task(watch())
        yield
        if task:
            task.cancel()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def local_programs_only(request: Request, call_next):
        if request.headers.get("host") not in allowed_hosts:
            return JSONResponse({"error": "forbidden host"}, status_code=403)
        if "origin" in request.headers:
            return JSONResponse({"error": "web pages may not use the speech server"}, status_code=403)
        if request.method == "POST" and \
                request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return JSONResponse({"error": "POST bodies must be application/json"}, status_code=415)
        return await call_next(request)

    async def body(request: Request) -> dict:
        raw = await request.body()
        if not raw.strip():
            return {}
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "body is not valid JSON") from None
        if not isinstance(data, dict):
            raise HTTPException(400, "body must be a JSON object")
        return data

    @app.post("/v1/speech")
    async def speech(request: Request):
        b = await body(request)
        voice = b.get("voice")
        return await run_in_threadpool(service.speak, str(b.get("text") or ""),
                                       str(voice) if voice else None, str(b.get("format") or "opus"))

    @app.get("/v1/voices")
    async def voices():
        return await run_in_threadpool(service.voices)

    @app.get("/v1/status")
    async def status():
        return service.status()

    @app.get("/v1/logs")
    async def logs(since: int = 0):
        return service.logs_since(since)

    @app.post("/v1/cache/clear")
    async def clear(request: Request):
        await body(request)
        return await run_in_threadpool(service.clear_cache)

    @app.post("/v1/stop")
    async def stop(request: Request):
        await body(request)
        service.log("Asked to stop")
        service.stop_requested = True
        return {"stopping": True}

    @app.get("/v1/health")
    async def health():
        return {"ok": True, "service": "cc-speech", "ready": service.status()["ready"]}

    return app
