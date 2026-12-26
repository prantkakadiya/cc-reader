"""Settings. Every path is derived from the environment; nothing personal is hardcoded."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

def config_path() -> Path:
    """``$CC_READER_CONFIG``, else ``~/.config/cc-reader/config.toml`` (or under ``$XDG_CONFIG_HOME``)."""
    if os.environ.get("CC_READER_CONFIG"):
        return Path(os.environ["CC_READER_CONFIG"]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base).expanduser() / "cc-reader" / "config.toml"


def _cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base).expanduser() / "cc-reader"


def _runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    return Path(base) / "cc-reader" if base else _cache_dir() / "run"


@dataclass
class Settings:
    port: int = 8765
    voice: str = "af_heart"
    shutdown_grace_seconds: float = 60.0
    runtime_dir: Path = field(default_factory=_runtime_dir)
    # where the Speech server (cc-speech) listens; empty = its own default ($CC_SPEECH_URL,
    # $CC_SPEECH_PORT or 8766). Its cache and idle settings belong to cc-speech.
    speech_url: str = ""

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def is_off(s: Settings) -> bool:
    """Turned off with ``cc-reader off`` or the page's Turn off button: hooks stay silent."""
    return (s.runtime_dir / "off").exists()


def set_off(s: Settings, off: bool) -> None:
    """The marker lives in the runtime dir (memory only on Linux), so a reboot turns cc-reader on."""
    marker = s.runtime_dir / "off"
    if off:
        s.runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        marker.touch()
    else:
        marker.unlink(missing_ok=True)


def load(path: Path | None = None) -> Settings:
    """Read the config file (see ``config_path``) if present; unknown keys are ignored."""
    s = Settings()
    path = path or config_path()
    if path.is_file():
        data = tomllib.loads(path.read_text())
        known = {f.name: f for f in fields(Settings)}
        for k, v in data.items():
            if k in known:
                cur = getattr(s, k)
                setattr(s, k, Path(v).expanduser() if isinstance(cur, Path) else type(cur)(v))
    if os.environ.get("CC_READER_PORT"):
        s.port = int(os.environ["CC_READER_PORT"])
    return s
