"""Speech module: caching, limits and word alignment, with the fake engine."""

import io

import soundfile as sf

from cc_speech.speech import EngineToken, FakeEngine, Speech, align_words


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def make(tmp_path, **kw):
    eng = FakeEngine()
    clock = kw.pop("clock", Clock())
    return eng, Speech(eng, tmp_path, clock=clock, **kw), clock


def test_clip_has_one_timing_per_word_and_valid_opus(tmp_path):
    _, sp, _ = make(tmp_path)
    c = sp.clip("Hello big world.", "af_heart")
    assert len(c.words) == 3
    assert c.words[0][0] == 0.0 and all(a <= b for a, b in c.words)
    data, sr = sf.read(io.BytesIO(c.audio))
    assert sr == 24000 and abs(len(data) / sr - c.duration) < 0.05


def test_same_text_and_voice_is_never_generated_twice(tmp_path):
    eng, sp, _ = make(tmp_path)
    a = sp.clip("Same line.", "af_heart")
    b = sp.clip("Same line.", "af_heart")
    assert eng.calls == [("Same line.", "af_heart")]
    assert a.words == b.words


def test_cache_survives_restart(tmp_path):
    eng, sp, _ = make(tmp_path)
    sp.clip("Persist me.", "af_heart")
    eng2 = FakeEngine()
    Speech(eng2, tmp_path, clock=sp.clock).clip("Persist me.", "af_heart")
    assert eng2.calls == []


def test_different_voice_is_a_different_clip(tmp_path):
    eng, sp, _ = make(tmp_path)
    sp.clip("Hi.", "af_heart")
    sp.clip("Hi.", "am_adam")
    assert len(eng.calls) == 2


def test_size_cap_evicts_least_recently_used(tmp_path):
    eng, sp, clock = make(tmp_path)
    sp.clip("First line here.", "af_heart")
    sp.max_bytes = int(sp.stats()["cacheBytes"] * 2.5)  # room for two clips
    clock.t += 10
    sp.clip("Second line here.", "af_heart")
    clock.t += 10
    sp.clip("Third line here.", "af_heart")
    assert sp.stats()["cacheBytes"] <= sp.max_bytes
    eng.calls.clear()
    sp.clip("Third line here.", "af_heart")
    assert eng.calls == []  # newest kept
    sp.clip("First line here.", "af_heart")
    assert eng.calls == [("First line here.", "af_heart")]  # oldest evicted


def test_old_clips_expire(tmp_path):
    clock = Clock()
    eng, sp, _ = make(tmp_path, max_days=14, clock=clock)
    sp.clip("Old line.", "af_heart")
    clock.t += 15 * 86400
    Speech(eng, tmp_path, max_days=14, clock=clock)  # prune happens on start
    eng.calls.clear()
    sp.clip("Old line.", "af_heart")
    assert eng.calls == [("Old line.", "af_heart")]


def test_stats_and_clear(tmp_path):
    _, sp, _ = make(tmp_path, max_mb=500)
    sp.clip("Something.", "af_heart")
    s = sp.stats()
    assert s["cacheBytes"] > 0 and s["cacheMaxBytes"] == 500 * 1024 * 1024
    assert s["device"] == "fake"
    sp.clear_cache()
    assert sp.stats()["cacheBytes"] == 0


def test_align_handles_punctuation_and_missing_times():
    toks = [EngineToken("Hello", 0.0, 0.4), EngineToken(",", None, None),
            EngineToken("app.py", 0.5, 1.0), EngineToken("now", None, None), EngineToken(".", 1.4, 1.4)]
    out = align_words("Hello, app.py now.", toks, 1.5)
    assert out[0] == [0.0, 0.4]
    assert out[1] == [0.5, 1.0]
    assert out[2][0] >= 1.0 and out[2][1] <= 1.5


def test_align_falls_back_to_interpolation_when_text_differs():
    toks = [EngineToken("totally", 0.0, 0.5), EngineToken("different", 0.5, 1.0)]
    out = align_words("one two three", toks, 3.0)
    assert len(out) == 3 and out[0][0] == 0.0 and out[-1][1] == 3.0
