"""Server: connects the Transcript reader, the Session registry and the Speech link to the page.

HTTP + WebSocket, bound to 127.0.0.1 only. Logs live in memory only (ADR 0003).
The voice is not loaded here: Clips come from the separate Speech server (cc-speech, ADR 0005).

Doc keys name a Document on the wire and are made only here: ``s:<session>`` for a Session,
``a:<session>:<agent>`` for a Subagent run. Sessions and Subagent runs are sent with their
``doc`` key; the page sends ``{"type": "view", "doc"}`` whenever it shows another Document.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from cc_speech.client import SpeechError

from .registry import Registry
from .speech_link import SpeechLink, SpeechPort
from .transcript import TranscriptFile, subagent_runs, subagent_transcript

WEB = Path(__file__).parent / "web"
REQUIRED_HEADER = "x-cc-reader"


def session_key(sid: str) -> str:
    return f"s:{sid}"


def agent_key(sid: str, agent_id: str) -> str:
    return f"a:{sid}:{agent_id}"


class Core:
    """Everything the routes need; testable without a network."""

    def __init__(self, port: int, speech: SpeechPort, registry: Registry,
                 notify: Callable[[str, str], None] | None = None,
                 default_voice: str = "af_heart",
                 mark_off: Callable[[], None] | None = None) -> None:
        self.port = port
        self.mark_off = mark_off
        self.registry = registry
        self.logs: collections.deque[str] = collections.deque(maxlen=500)
        self.clients: set[WebSocket] = set()
        self.docs: dict[str, TranscriptFile] = {}  # doc key -> its Transcript, read as it grows
        self.viewing: dict[WebSocket, str | None] = {}  # page -> the Subagent run it shows, if any
        self.agent_lists: dict[str, list[dict]] = {}
        self.alerts: dict[str, str] = {}
        self.notify = notify
        self.loop: asyncio.AbstractEventLoop | None = None
        self.last_browser_open = 0.0
        self.shutdown_requested = False
        self.speech = SpeechLink(speech, default_voice, log=lambda m: self.log(m), send=self._send_soon)

    # ---- logging ---------------------------------------------------------------
    def log(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')}  {msg}"
        self.logs.append(line)
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.broadcast({"type": "log", "line": line})))

    # ---- sessions --------------------------------------------------------------
    def sessions_json(self) -> list[dict]:
        return [{**s.to_json(), "doc": session_key(s.id), "alert": self.alerts.get(s.id)}
                for s in self.registry.running()]

    def hook(self, ev: dict) -> dict:
        kind = ev.get("event")
        sid = str(ev.get("session_id") or "")
        if not sid:
            raise HTTPException(400, "session_id required")
        if kind in ("start", "prompt", "permission"):
            if ev.get("transcript_path"):
                new = self.registry.get(sid) is None
                s = self.registry.register(sid, ev["transcript_path"], ev.get("cwd") or "", ev.get("pid"))
                key = session_key(sid)
                if key not in self.docs:
                    t = self.docs[key] = TranscriptFile(s.transcript)
                    t.poll()  # history is shown, never auto-read: it is the baseline
                    self._send_soon({"type": "blocks", "doc": key, "initial": True,
                                     "blocks": [b.to_json() for b in t.doc.blocks]})
                if new:
                    self.log(f"Session started: {s.project}")
        if kind == "prompt":
            self.alerts.pop(sid, None)
        if kind == "permission":
            s = self.registry.get(sid)
            project = s.project if s else "Claude Code"
            msg = f"{project} needs your permission"
            self.alerts[sid] = msg
            self.log(f"Permission alert: {project}")
            if self.notify:
                self.notify("cc-reader", msg)
            self._send_soon({"type": "alert", "session": sid, "message": msg})
        if kind == "end":
            s = self.registry.get(sid)
            self.registry.unregister(sid)
            self._forget(sid)
            if s:
                self.log(f"Session ended: {s.project}")
        self._send_soon({"type": "sessions", "sessions": self.sessions_json()})
        open_browser = False
        if kind == "start" and not self.clients and time.monotonic() - self.last_browser_open > 15:
            open_browser = True
            self.last_browser_open = time.monotonic()
        return {"ok": True, "openBrowser": open_browser}

    def _forget(self, sid: str) -> None:
        for a in self.agent_lists.pop(sid, []):
            self.docs.pop(a["doc"], None)
        self.docs.pop(session_key(sid), None)
        self.alerts.pop(sid, None)

    # ---- Subagent runs -------------------------------------------------------------
    def subagents(self, sid: str) -> list[dict]:
        """The Session's Subagent runs as last sent, each with its doc key."""
        if sid not in self.agent_lists:
            self._scan_agents(sid)
        return self.agent_lists.get(sid, [])

    def _scan_agents(self, sid: str) -> bool:
        """Look for new or finished Subagent runs; True if the list changed."""
        s = self.registry.get(sid)
        runs = [{**r, "doc": agent_key(sid, r["agentId"])} for r in subagent_runs(s.transcript, sid)] if s else []
        if runs == self.agent_lists.get(sid):
            return False
        self.agent_lists[sid] = runs
        return True

    def _agent_transcript(self, key: str) -> TranscriptFile | None:
        """Only keys this server sent are opened: the page never makes its own."""
        for sid, runs in self.agent_lists.items():
            for r in runs:
                if r["doc"] != key:
                    continue
                if key in self.docs:
                    return self.docs[key]
                s = self.registry.get(sid)
                if s and (path := subagent_transcript(s.transcript, sid, r["agentId"])):
                    t = self.docs[key] = TranscriptFile(path)
                    t.poll()  # baseline: what exists now is sent as the initial Document
                    return t
        return None

    # ---- the watcher -------------------------------------------------------------
    async def tick(self) -> None:
        dead = self.registry.reap()
        for sid in dead:
            self.log(f"Session closed (process gone): {sid[:8]}")
            self._forget(sid)
        sessions_changed = bool(dead)
        viewed = set(self.viewing.values())
        for s in self.registry.running():
            key = session_key(s.id)
            if key in self.docs:
                new = self.docs[key].poll()
                if new:
                    if any(b.readable for b in new):
                        self.registry.touch(s.id)
                        sessions_changed = True
                    await self.broadcast({"type": "blocks", "doc": key, "blocks": [b.to_json() for b in new]})
            for r in self.agent_lists.get(s.id, []):
                t = self.docs.get(r["doc"])
                if r["doc"] in viewed and t and (new := t.poll()):
                    await self.broadcast({"type": "blocks", "doc": r["doc"], "blocks": [b.to_json() for b in new]},
                                         only=lambda ws, k=r["doc"]: self.viewing.get(ws) == k)
            if self._scan_agents(s.id):
                await self.broadcast({"type": "subagents", "session": s.id, "agents": self.agent_lists[s.id]})
        if sessions_changed:
            await self.broadcast({"type": "sessions", "sessions": self.sessions_json()})
        # an open page keeps it running (it's small; the voice stops on its own), so the page stays
        # connected and the next Session's start hook finds it instead of opening another tab
        if self.registry.should_shutdown() and not self.clients and not self.shutdown_requested:
            self.shutdown_requested = True
            self.log("No Claude Code sessions left and no page open: shutting down")

    async def view(self, ws: WebSocket, key: str) -> None:
        """The page now shows ``key``. Only a viewed Subagent run is followed, and only for that page."""
        t = self._agent_transcript(key)
        self.viewing[ws] = key if t else None
        if t:
            # never poll here: new output must reach every page through tick()
            await ws.send_json({"type": "blocks", "doc": key, "initial": True,
                                "blocks": [b.to_json() for b in t.doc.blocks]})

    async def turn_off(self) -> None:
        """Stay off until ``cc-reader on``: mark it for the hooks, tell the pages, stop the voice, shut down."""
        if self.mark_off:
            self.mark_off()
        self.log("Turned off: run `cc-reader on` to turn it back on")
        await self.broadcast({"type": "off"})
        await run_in_threadpool(self.speech.close)
        self.shutdown_requested = True

    # ---- websocket fan-out ----------------------------------------------------------
    async def broadcast(self, msg: dict, only: Callable[[WebSocket], bool] | None = None) -> None:
        for ws in list(self.clients):
            if only and not only(ws):
                continue
            try:
                await ws.send_json(msg)
            except Exception:  # noqa: BLE001
                self.clients.discard(ws)

    def _send_soon(self, msg: dict) -> None:
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.broadcast(msg)))

    def session_blocks(self, sid: str) -> list[dict]:
        t = self.docs.get(session_key(sid))
        return [b.to_json() for b in t.doc.blocks] if t else []


def desktop_notify(title: str, body: str) -> None:
    exe = shutil.which("notify-send")
    if exe:
        subprocess.Popen([exe, "--app-name=cc-reader", "--urgency=normal", title, body],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def create_app(core: Core, poll_interval: float | None = 0.3,
               on_shutdown: Callable[[], None] | None = None) -> FastAPI:
    allowed_hosts = {f"127.0.0.1:{core.port}", f"localhost:{core.port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}

    async def lifespan(app):
        core.loop = asyncio.get_running_loop()
        core.speech.start()
        task = None
        if poll_interval:
            async def run():
                stats_every, n = max(1, int(5 / poll_interval)), 0
                while True:
                    try:
                        await core.tick()
                        n += 1
                        if n % stats_every == 0:
                            await run_in_threadpool(core.speech.refresh)
                            if core.clients:
                                await core.broadcast({"type": "stats", "stats": core.speech.stats()})
                    except Exception as e:  # noqa: BLE001
                        core.log(f"Watcher error: {type(e).__name__}: {e}")
                    if core.shutdown_requested and on_shutdown:
                        on_shutdown()
                        return
                    await asyncio.sleep(poll_interval)
            task = asyncio.create_task(run())
        yield
        if task:
            task.cancel()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.headers.get("host") not in allowed_hosts:
            return JSONResponse({"error": "forbidden host"}, status_code=403)
        if request.method == "POST" and request.headers.get(REQUIRED_HEADER) != "1":
            return JSONResponse({"error": "missing header"}, status_code=403)
        return await call_next(request)

    @app.get("/")
    async def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.post("/api/hook")
    async def hook(request: Request):
        return core.hook(await request.json())

    @app.post("/api/clip")
    async def clip(request: Request):
        body = await request.json()
        try:  # starts the Speech server again if it stopped while idle
            c = await run_in_threadpool(core.speech.speak, str(body.get("text") or ""), str(body.get("voice") or "") or None)
        except SpeechError as e:
            raise HTTPException(e.status if e.status in (400, 413) else 503, str(e)) from None
        return {"words": c.words, "duration": c.duration, "audio": base64.b64encode(c.audio).decode()}

    @app.get("/api/stats")
    async def stats():
        return core.speech.stats()

    @app.post("/api/off")
    async def off():
        await core.turn_off()
        return {"off": True}

    @app.post("/api/cache/clear")
    async def clear():
        try:
            return await run_in_threadpool(core.speech.clear_cache)
        except SpeechError as e:
            raise HTTPException(503, str(e)) from None

    @app.get("/api/health")
    async def health():
        return {"ok": True, "pageConnected": bool(core.clients)}

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        if ws.headers.get("host") not in allowed_hosts or ws.headers.get("origin") not in allowed_origins:
            await ws.close(code=1008)
            return
        await ws.accept()
        core.clients.add(ws)
        core.viewing[ws] = None
        try:
            await ws.send_json({
                "type": "hello",
                "sessions": core.sessions_json(),
                "voices": core.speech.voices,
                "defaultVoice": core.speech.default_voice,
                "stats": core.speech.stats(),
                "logs": list(core.logs),
            })
            for s in core.registry.running():
                await ws.send_json({"type": "blocks", "doc": session_key(s.id), "initial": True,
                                    "blocks": core.session_blocks(s.id)})
                await ws.send_json({"type": "subagents", "session": s.id, "agents": core.subagents(s.id)})
            while True:
                msg = await ws.receive_json()
                if msg.get("type") == "view":
                    await core.view(ws, str(msg.get("doc") or ""))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            core.clients.discard(ws)
            core.viewing.pop(ws, None)

    return app
