"""The real Kokoro engine. Skipped unless a CUDA GPU is present.

Run explicitly with:  uv run pytest -m gpu
"""

import pytest

torch = pytest.importorskip("torch")
pytestmark = [
    pytest.mark.gpu,
    pytest.mark.skipif(not torch.cuda.is_available(), reason="needs a CUDA GPU"),
]


@pytest.fixture(scope="module")
def engine():
    from cc_speech.kokoro_engine import KokoroEngine
    return KokoroEngine(log=lambda m: None)


def test_real_audio_with_ordered_word_timings(engine, tmp_path):
    from cc_speech.speech import Speech

    sp = Speech(engine, tmp_path)
    text = "Open app.py, then run the 3 tests — quickly."
    c = sp.clip(text, "af_heart")
    assert c.duration > 1.0
    assert len(c.words) == len(text.split())
    starts = [a for a, _ in c.words]
    assert starts == sorted(starts)
    assert c.words[-1][1] <= c.duration + 0.01
    assert sp.stats()["device"] == "cuda" and sp.stats()["gpuMemMb"] > 0


def test_a_gpu_error_says_the_engine_is_broken(engine, monkeypatch):
    from cc_speech.speech import EngineBroken

    def boom(text, voice):
        raise torch.cuda.OutOfMemoryError("CUDA out of memory (simulated)")

    monkeypatch.setattr(engine, "_run", boom)
    with pytest.raises(EngineBroken, match="out of memory"):
        engine.synthesize("Still talking.", "af_heart")
