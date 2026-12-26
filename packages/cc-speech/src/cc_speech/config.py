"""Speech server settings. Every path is derived from the environment; nothing personal is hardcoded."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PORT = 8766
MAX_TEXT = 5000  # characters per speech request


def default_port() -> int:
    return int(os.environ.get("CC_SPEECH_PORT") or DEFAULT_PORT)


def _env(name: str, default: float) -> float:
    return float(os.environ.get(name) or default)


def _cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base).expanduser() / "cc-speech"


@dataclass
class Settings:
    port: int = field(default_factory=default_port)
    voice: str = "af_heart"          # used when a request names no Voice
    # each default can also come from the environment, e.g. CC_SPEECH_IDLE_MINUTES=30
    idle_minutes: float = field(default_factory=lambda: _env("CC_SPEECH_IDLE_MINUTES", 10))  # 0 = never stop
    cache_dir: Path = field(default_factory=_cache_dir)
    cache_max_mb: float = field(default_factory=lambda: _env("CC_SPEECH_CACHE_MAX_MB", 500))
    cache_max_days: float = field(default_factory=lambda: _env("CC_SPEECH_CACHE_MAX_DAYS", 14))

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"
