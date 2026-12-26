"""Speech: the Clip for a piece of text in a Voice.

Interface
---------
``Speech(engine, cache_dir, max_mb, max_days)``
``speech.clip(text, voice) -> Clip``   cached on disk; the same text+Voice is never generated twice.
``speech.stats() -> dict``             cache size/limit, device, why, GPU memory.
``speech.clear_cache()``
``speech.voices() -> list[str]``

``clip`` raises ``EngineBroken`` when the graphics card fails mid-generation: the engine is
unusable until its process restarts.

A *word* is a maximal run of non-whitespace characters in ``text``; ``Clip.words``
has one ``[start, end]`` (seconds) per word, in order. The engine plugs in at an
internal seam (``Engine``): the real Kokoro engine, or ``FakeEngine`` for tests.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

import numpy as np
import soundfile as sf


@dataclass
class Clip:
    audio: bytes  # Ogg Opus
    words: list[list[float]]
    duration: float

    def meta(self) -> dict:
        return {"words": self.words, "duration": self.duration}

    def wav(self) -> bytes:
        """The same audio as 16-bit WAV, for apps that can't play Opus."""
        data, sr = sf.read(io.BytesIO(self.audio), dtype="float32")
        buf = io.BytesIO()
        sf.write(buf, data, sr, format="WAV", subtype="PCM_16")
        return buf.getvalue()


class EngineBroken(RuntimeError):
    """The engine can't go on (e.g. a CUDA error); only a fresh process brings it back."""


@dataclass
class EngineToken:
    text: str
    start: float | None
    end: float | None


class Engine(Protocol):
    model_id: str

    def synthesize(self, text: str, voice: str) -> tuple[np.ndarray, int, list[EngineToken]]: ...
    def voices(self) -> list[str]: ...
    def status(self) -> dict: ...


class FakeEngine:
    """Silent audio with predictable timings: 0.1 s per character, words laid end to end."""

    model_id = "fake-1"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.broken: str | None = None  # set to make the next synthesize raise EngineBroken

    def synthesize(self, text, voice):
        if self.broken:
            raise EngineBroken(self.broken)
        self.calls.append((text, voice))
        sr = 24000
        tokens, t = [], 0.0
        for w in text.split():
            d = 0.1 * len(w)
            tokens.append(EngineToken(w, t, t + d))
            t += d + 0.05
        return np.zeros(int(sr * max(t, 0.2)), dtype=np.float32), sr, tokens

    def voices(self):
        return ["af_heart", "am_adam"]

    def status(self):
        return {"device": "fake", "deviceLabel": "test engine", "gpuMemMb": None}


# ---- word alignment --------------------------------------------------------------
def _norm(s: str) -> str:
    return re.sub(r"[^0-9a-z]", "", s.lower())


def align_words(text: str, tokens: list[EngineToken], duration: float) -> list[list[float]]:
    """Map engine tokens onto the whitespace-separated words of ``text``."""
    words = text.split()
    stream, owner = [], []
    for ti, tok in enumerate(tokens):
        for ch in _norm(tok.text):
            stream.append(ch)
            owner.append(ti)
    joined = "".join(stream)

    def tok_time(ti: int, which: str) -> float | None:
        return tokens[ti].start if which == "start" else tokens[ti].end

    out: list[list[float] | None] = []
    ptr = 0
    for w in words:
        nw = _norm(w)
        pos = joined.find(nw, ptr) if nw else -1
        if pos < 0 or pos - ptr > 40:
            out.append(None)
            continue
        s, e = tok_time(owner[pos], "start"), tok_time(owner[pos + len(nw) - 1], "end")
        ptr = pos + len(nw)
        out.append([s, e] if s is not None and e is not None else None)

    # fill gaps by interpolating between known neighbours (by character length)
    n = len(words)
    i = 0
    while i < n:
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < n and out[j] is None:
            j += 1
        lo = out[i - 1][1] if i > 0 else 0.0
        hi = out[j][0] if j < n else duration
        span = words[i:j]
        total = sum(len(x) for x in span) or 1
        t = lo
        for k, x in enumerate(span):
            d = (hi - lo) * len(x) / total
            out[i + k] = [t, t + d]
            t += d
        i = j
    return [[round(a, 3), round(max(a, b), 3)] for a, b in out]  # type: ignore[misc]


# ---- the module ----------------------------------------------------------------------
class Speech:
    def __init__(self, engine: Engine, cache_dir: Path, max_mb: float = 500, max_days: float = 14,
                 clock: Callable[[], float] = time.time, log: Callable[[str], None] = lambda m: None) -> None:
        self.engine = engine
        self.dir = Path(cache_dir) / "clips"
        self.max_bytes = int(max_mb * 1024 * 1024)
        self.max_age = max_days * 86400
        self.clock = clock
        self.log = log
        self._engine_lock = threading.Lock()
        self._lock = threading.Lock()
        self._inflight: dict[str, threading.Event] = {}
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir.parent, 0o700)
        self._prune()

    # -- public
    def clip(self, text: str, voice: str) -> Clip:
        key = hashlib.sha256(f"{self.engine.model_id}\0{voice}\0{text}".encode()).hexdigest()
        while True:
            c = self._load(key)
            if c:
                return c
            with self._lock:
                ev = self._inflight.get(key)
                if ev is None:
                    ev = self._inflight[key] = threading.Event()
                    owner = True
                else:
                    owner = False
            if not owner:
                ev.wait()
                continue
            try:
                c = self._generate(text, voice)
                self._store(key, c)
                return c
            finally:
                with self._lock:
                    self._inflight.pop(key, None)
                ev.set()

    def stats(self) -> dict:
        return {
            "cacheBytes": self._size(),
            "cacheMaxBytes": self.max_bytes,
            **self.engine.status(),
        }

    def clear_cache(self) -> None:
        for p in self.dir.glob("*/*"):
            p.unlink(missing_ok=True)
        self.log("Cache cleared")

    def voices(self) -> list[str]:
        return self.engine.voices()

    # -- internals
    def _generate(self, text: str, voice: str) -> Clip:
        with self._engine_lock:
            audio, sr, tokens = self.engine.synthesize(text, voice)
        duration = len(audio) / sr
        buf = io.BytesIO()
        sf.write(buf, audio.astype(np.float32), sr, format="OGG", subtype="OPUS")
        return Clip(buf.getvalue(), align_words(text, tokens, duration), round(duration, 3))

    def _paths(self, key: str) -> tuple[Path, Path]:
        d = self.dir / key[:2]
        return d / f"{key}.ogg", d / f"{key}.json"

    def _load(self, key: str) -> Clip | None:
        a, m = self._paths(key)
        try:
            meta = json.loads(m.read_text())
            audio = a.read_bytes()
        except (OSError, ValueError):
            return None
        now = self.clock()
        for p in (a, m):
            try:
                os.utime(p, (now, now))  # most recently used survives eviction
            except OSError:
                pass
        return Clip(audio, meta["words"], meta["duration"])

    def _store(self, key: str, c: Clip) -> None:
        a, m = self._paths(key)
        a.parent.mkdir(exist_ok=True)
        now = self.clock()
        a.write_bytes(c.audio)
        m.write_text(json.dumps(c.meta()))
        for p in (a, m):
            os.utime(p, (now, now))
        self._prune()

    def _files(self) -> list[tuple[float, int, Path]]:
        out = []
        for p in self.dir.glob("*/*"):
            try:
                st = p.stat()
            except OSError:
                continue
            out.append((st.st_mtime, st.st_size, p))
        return out

    def _size(self) -> int:
        return sum(s for _, s, _ in self._files())

    def _prune(self) -> None:
        files = sorted(self._files(), key=lambda f: f[0])
        cutoff = self.clock() - self.max_age
        total = sum(s for _, s, _ in files)
        removed = 0
        for mtime, size, p in files:
            if mtime >= cutoff and total <= self.max_bytes:
                break
            p.unlink(missing_ok=True)
            total -= size
            removed += 1
        if removed:
            self.log(f"Cache: removed {removed} old files")
