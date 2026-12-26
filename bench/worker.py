"""Benchmark worker: runs the Kokoro ONNX model on ONE device and prints JSON.

Runs in its own throwaway environment (see bench.py) because the CUDA and
OpenVINO builds of ONNX Runtime cannot be installed together (ADR 0002).
Needs only numpy + one onnxruntime build. Never imports cc_reader.
"""

import json
import resource
import subprocess
import sys
import time


def gpu_mem_mb(pid: int) -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for row in out.strip().splitlines():
        p, mem = [x.strip() for x in row.split(",")]
        if p == str(pid):
            return int(mem)
    return None


def main() -> None:
    device, model_path, inputs_path = sys.argv[1:4]
    import os

    import numpy as np
    import onnxruntime as ort

    if device == "cuda":
        try:
            ort.preload_dlls()  # CUDA/cuDNN from pip packages if present, else the system's
        except Exception:  # noqa: BLE001
            pass
        # exhaustive cuDNN search re-runs for every new sentence length; heuristic is the fair setting
        providers = [("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"})]
    elif device == "intel-gpu":
        providers = [("OpenVINOExecutionProvider", {"device_type": "GPU"})]
    else:
        providers = ["CPUExecutionProvider"]

    data = np.load(inputs_path)
    sentences = [(data[f"ids{i}"], data[f"style{i}"]) for i in range(int(data["n"]))]

    t0 = time.perf_counter()
    so = ort.SessionOptions()
    so.log_severity_level = 3
    sess = ort.InferenceSession(model_path, sess_options=so, providers=providers)
    load_s = time.perf_counter() - t0
    used = sess.get_providers()[0]
    wanted = providers[0] if isinstance(providers[0], str) else providers[0][0]
    if used != wanted:
        raise RuntimeError(f"{wanted} unavailable (fell back to {used})")
    names = [i.name for i in sess.get_inputs()]

    def run(ids, style):
        feed = {"input_ids": ids, "style": style, "speed": np.ones(1, dtype=np.float32)}
        return sess.run(None, {k: v for k, v in feed.items() if k in names})[0]

    run(*sentences[0])  # warm-up (first run compiles kernels)
    per, audio_s = [], 0.0
    for ids, style in sentences:
        t = time.perf_counter()
        wav = run(ids, style)
        per.append(time.perf_counter() - t)
        audio_s += wav.size / 24000
    gen_s = sum(per)
    print(json.dumps({
        "device": device,
        "provider": used,
        "load_s": round(load_s, 2),
        "gen_s": round(gen_s, 3),
        "audio_s": round(audio_s, 2),
        "speed_x": round(audio_s / gen_s, 1),
        "per_sentence_ms": round(1000 * gen_s / len(per)),
        "ram_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
        "gpu_mb": gpu_mem_mb(os.getpid()) if device == "cuda" else None,
    }))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        # ONNX Runtime errors start with long internal prefixes; the cause is on the last line
        lines = [ln.strip() for ln in str(e).splitlines() if ln.strip()]
        print(json.dumps({"device": sys.argv[1] if len(sys.argv) > 1 else "?",
                          "error": f"{type(e).__name__}: {lines[-1] if lines else ''}"[:300]}))
