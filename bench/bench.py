"""Compare Kokoro speed on NVIDIA GPU, Intel integrated GPU and CPU.

    uv run python bench/bench.py                 # fixed English paragraph
    uv run python bench/bench.py --text my.txt   # your own text
    uv run python bench/bench.py --devices cpu,cuda

Not part of the app (SPEC: Benchmark). The same ONNX model runs on every
device, each in its own throwaway environment created by ``uv``:

    cuda       onnxruntime-gpu        (CUDAExecutionProvider)
    intel-gpu  onnxruntime-openvino   (OpenVINO, device GPU; needs intel-compute-runtime)
    cpu        onnxruntime            (CPUExecutionProvider)

Text is turned into model inputs once, here, with the official kokoro package,
so every device gets identical inputs and only inference is timed.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ONNX_REPO = "onnx-community/Kokoro-82M-v1.0-ONNX"
ONNX_FILE = "onnx/model.onnx"
DEFAULT_TEXT = (
    "Claude finished the refactor and all forty two tests pass. "
    "The new reader watches each transcript file and splits Claude's replies into sentences. "
    "Every sentence becomes one clip, with a start and end time for each word. "
    "Code blocks are shown on screen but never read aloud. "
    "If the graphics card runs out of memory, the voice keeps going on the processor instead. "
    "This paragraph exists only to give every device the same amount of work."
)
DEVICES = {
    "cuda": ["onnxruntime-gpu[cuda,cudnn]"],
    "intel-gpu": ["onnxruntime-openvino"],
    "cpu": ["onnxruntime"],
}
LABELS = {"cuda": "NVIDIA GPU (CUDA)", "intel-gpu": "Intel iGPU (OpenVINO)", "cpu": "CPU"}


def prepare_inputs(text: str, voice: str, out: Path) -> int:
    from kokoro import KModel, KPipeline

    model = KModel(repo_id="hexgrad/Kokoro-82M")
    pipe = KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M", model=False)
    pack = pipe.load_voice(voice)
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    arrays: dict[str, np.ndarray] = {}
    n = 0
    for s in sentences:
        for r in pipe(s, voice=voice):
            ps = r.phonemes[:510]
            ids = [0] + [model.vocab[p] for p in ps if p in model.vocab] + [0]
            arrays[f"ids{n}"] = np.array([ids], dtype=np.int64)
            arrays[f"style{n}"] = pack[len(ps) - 1].numpy().astype(np.float32).reshape(1, -1)
            n += 1
    arrays["n"] = np.array(n)
    np.savez(out, **arrays)
    return n


def model_path() -> str:
    from huggingface_hub import hf_hub_download
    return hf_hub_download(ONNX_REPO, ONNX_FILE)


def run_device(device: str, model: str, inputs: Path) -> dict:
    uv = shutil.which("uv")
    if not uv:
        return {"device": device, "error": "uv not found on PATH"}
    cmd = [uv, "run", "--no-project", "--quiet", "--python", "3.12"]
    for pkg in DEVICES[device] + ["numpy"]:
        cmd += ["--with", pkg]
    cmd += ["python", str(HERE / "worker.py"), device, model, str(inputs)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
    except subprocess.TimeoutExpired:
        return {"device": device, "error": "timed out"}
    for line in reversed(p.stdout.strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    err = (p.stderr.strip().splitlines() or ["no output"])[-1]
    return {"device": device, "error": err[:300]}


def explain(device: str, error: str) -> str:
    short = error if len(error) <= 90 else error[:87] + "…"
    low = error.lower()
    if device == "intel-gpu" and "linear_onnx" in low:
        # Kokoro's sine generator resizes 3-D tensors; the Intel GPU plugin only supports 2-D/4-D/5-D.
        # Rewriting the model gets past this, but on an integrated GPU it then runs ~15x slower than real time.
        return "Kokoro uses an operation the Intel GPU plugin can't run (3-D linear resize)"
    if device == "intel-gpu" and any(s in low for s in ("device with \"gpu\" name is not registered",
                                                         "no device", "not found", "can't find")):
        return "OpenVINO found no Intel GPU. Driver missing? Install Intel's compute runtime (apt: intel-opencl-icd, dnf: intel-compute-runtime)"
    return short


def table(results: list[dict]) -> str:
    head = ["Device", "Load (s)", "Speed", "Per sentence", "RAM", "GPU mem", "Status"]
    rows = []
    for r in results:
        d = r["device"]
        if "error" in r:
            rows.append([LABELS.get(d, d), "-", "-", "-", "-", "-", explain(d, r["error"])])
        else:
            rows.append([LABELS.get(d, d), f'{r["load_s"]}', f'{r["speed_x"]}× real time',
                         f'{r["per_sentence_ms"]} ms', f'{r["ram_mb"]} MB',
                         f'{r["gpu_mb"]} MB' if r.get("gpu_mb") else "-", "ok"])
    widths = [max(len(str(x)) for x in col) for col in zip(head, *rows)]
    fmt = lambda row: "  ".join(str(x).ljust(w) for x, w in zip(row, widths))  # noqa: E731
    return "\n".join([fmt(head), fmt(["-" * w for w in widths]), *map(fmt, rows)])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--text", type=Path, help="a text file to read instead of the fixed paragraph")
    ap.add_argument("--devices", default="cuda,intel-gpu,cpu")
    ap.add_argument("--voice", default="af_heart")
    a = ap.parse_args()
    text = a.text.read_text() if a.text else DEFAULT_TEXT
    devices = [d.strip() for d in a.devices.split(",") if d.strip() in DEVICES]
    with tempfile.TemporaryDirectory(prefix="cc-reader-bench-") as tmp:
        inputs = Path(tmp) / "inputs.npz"
        print("Preparing inputs…", file=sys.stderr)
        n = prepare_inputs(text, a.voice, inputs)
        print("Fetching ONNX model…", file=sys.stderr)
        model = model_path()
        results = []
        for d in devices:
            print(f"Running {LABELS[d]} (first run builds its environment, this can take a while)…",
                  file=sys.stderr)
            results.append(run_device(d, model, inputs))
    print(f"\n{n} sentences, voice {a.voice}\n")
    print(table(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
