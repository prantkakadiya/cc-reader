# Official PyTorch `kokoro` in the app, ONNX Kokoro in the benchmark

The app uses the official `kokoro` package because it returns word timestamps aligned to the original words, which word highlighting and start-from-word depend on; the ONNX export only gives per-phoneme durations, leaving word alignment for us to write and get wrong. The separate benchmark uses the ONNX export instead because it is the only way to run the same model on the NVIDIA GPU, the Intel iGPU (via OpenVINO) and the CPU for a fair comparison. The two deliberately share no code.

## Considered Options

- ONNX everywhere: one engine, but word alignment becomes our problem and the app pulls in the iGPU support it doesn't need.
- PyTorch everywhere: PyTorch has no supported path to Intel integrated GPUs, so the benchmark couldn't cover it.
