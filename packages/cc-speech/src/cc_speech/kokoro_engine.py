"""The real voice engine: official ``kokoro`` package (ADR 0002) on an NVIDIA GPU only (ADR 0006)."""

from __future__ import annotations

import os
from typing import Callable

import numpy as np

from .speech import EngineBroken, EngineToken

ENGLISH_VOICES = [
    "af_heart", "af_alloy", "af_aoede", "af_bella", "af_jessica", "af_kore", "af_nicole",
    "af_nova", "af_river", "af_sarah", "af_sky",
    "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael", "am_onyx",
    "am_puck", "am_santa",
    "bf_alice", "bf_emma", "bf_isabella", "bf_lily",
    "bm_daniel", "bm_fable", "bm_george", "bm_lewis",
]
REPO = "hexgrad/Kokoro-82M"


class KokoroEngine:
    """Loads Kokoro onto the GPU. Raises if there is no usable NVIDIA GPU; there is no CPU mode."""

    model_id = "kokoro-82m-v1.0"

    def __init__(self, log: Callable[[str], None] = print) -> None:
        import torch
        from kokoro import KModel, KPipeline

        if not torch.cuda.is_available():
            raise RuntimeError("no NVIDIA GPU with CUDA found: cc-speech needs one")
        self._torch = torch
        self.model = KModel(repo_id=REPO).eval().to("cuda")
        self.pipelines = {
            lang: KPipeline(lang_code=lang, repo_id=REPO, model=self.model) for lang in ("a", "b")
        }
        # once weights are cached, don't ask the network again
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        log(f"Model loaded on {self._gpu_name()} (CUDA)")

    def _gpu_name(self) -> str:
        return self._torch.cuda.get_device_name(0)

    def synthesize(self, text: str, voice: str):
        try:
            return self._run(text, voice)
        except Exception as e:  # noqa: BLE001
            if _is_gpu_error(self._torch, e):
                raise EngineBroken(_short(e)) from e
            raise

    def _run(self, text: str, voice: str):
        pipe = self.pipelines["b" if voice.startswith("b") else "a"]
        chunks, tokens, offset, sr = [], [], 0.0, 24000
        for result in pipe(text, voice=voice, split_pattern=None):
            audio = result.audio
            if audio is None:
                continue
            audio = audio.detach().cpu().numpy().astype(np.float32)
            for t in result.tokens or []:
                tokens.append(EngineToken(
                    t.text,
                    None if t.start_ts is None else t.start_ts + offset,
                    None if t.end_ts is None else t.end_ts + offset,
                ))
            chunks.append(audio)
            offset += len(audio) / sr
        audio = np.concatenate(chunks) if chunks else np.zeros(sr // 5, dtype=np.float32)
        return audio, sr, tokens

    def voices(self) -> list[str]:
        return ENGLISH_VOICES

    def status(self) -> dict:
        return {"device": "cuda", "deviceLabel": f"{self._gpu_name()} (CUDA)",
                "gpuMemMb": round(self._torch.cuda.memory_reserved(0) / 1024 / 1024)}


def _is_gpu_error(torch, e: Exception) -> bool:
    if isinstance(e, getattr(torch.cuda, "OutOfMemoryError", ())):
        return True
    msg = str(e)
    return isinstance(e, RuntimeError) and ("CUDA" in msg or "cuda" in msg or "cuDNN" in msg)


def _short(e: Exception) -> str:
    s = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
    return s[:160]
