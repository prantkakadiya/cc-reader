"""Session registry: which Sessions are running, in "last output" order.

Interface
---------
``Registry(is_alive, clock, grace_seconds)``
``register(session_id, transcript, cwd, pid) -> Session``   idempotent
``unregister(session_id)``
``touch(session_id)``           the Session produced new output now
``reap() -> list[str]``         drop Sessions whose process has died; returns their ids
``running() -> list[Session]``  most recent output first
``should_shutdown() -> bool``   no Sessions for at least ``grace_seconds``
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class Session:
    id: str
    transcript: Path
    cwd: str
    pid: int | None
    last_output: float

    @property
    def project(self) -> str:
        return Path(self.cwd).name or self.cwd

    def to_json(self) -> dict:
        return {"id": self.id, "project": self.project, "lastOutput": self.last_output}


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return True  # unknown process: rely on SessionEnd
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Registry:
    def __init__(self, is_alive: Callable[[int | None], bool] = pid_alive,
                 clock: Callable[[], float] = time.monotonic, grace_seconds: float = 60.0) -> None:
        self.is_alive = is_alive
        self.clock = clock
        self.grace = grace_seconds
        self._sessions: dict[str, Session] = {}
        self._empty_since: float | None = clock()

    def register(self, session_id: str, transcript: str | Path, cwd: str, pid: int | None) -> Session:
        s = self._sessions.get(session_id)
        if s:
            s.transcript, s.cwd = Path(transcript), cwd or s.cwd
            s.pid = pid or s.pid
        else:
            s = self._sessions[session_id] = Session(session_id, Path(transcript), cwd, pid, 0.0)
        self._empty_since = None
        return s

    def unregister(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)
        self._mark_if_empty()

    def touch(self, session_id: str) -> None:
        if session_id in self._sessions:
            self._sessions[session_id].last_output = self.clock()

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def reap(self) -> list[str]:
        dead = [sid for sid, s in self._sessions.items() if not self.is_alive(s.pid)]
        for sid in dead:
            del self._sessions[sid]
        self._mark_if_empty()
        return dead

    def running(self) -> list[Session]:
        return sorted(self._sessions.values(), key=lambda s: s.last_output, reverse=True)

    def should_shutdown(self) -> bool:
        return self._empty_since is not None and self.clock() - self._empty_since >= self.grace

    def _mark_if_empty(self) -> None:
        if not self._sessions and self._empty_since is None:
            self._empty_since = self.clock()
