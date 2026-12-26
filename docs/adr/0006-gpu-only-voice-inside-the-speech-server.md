# The voice runs on the GPU only, inside the Speech server process

Supersedes ADR 0004.

The CPU path was removed to make the voice simpler. The Kokoro engine now loads straight into the Speech server process on the NVIDIA GPU; there is no CPU mode, no battery switching and no separate voice process. Without a GPU the Speech server says so (status `error`, 503 on every speech request) instead of falling back. The graphics card is still freed when idle, because the whole Speech server stops after 10 minutes without a speech request (ADR 0005). If the card fails while speaking (a CUDA error or running out of memory), the Speech server answers 503 and stops itself, and the next request starts a fresh process: recovery is "restart the process", which replaces the old supervisor that watched, restarted and swapped voice processes.

The costs: on a laptop running on battery the card stays powered while the Speech server is running; a laptop without an NVIDIA GPU can't use the voice; and a broken card costs a few seconds of model loading on the next Line. In exchange, about 250 lines of process supervision and its failure modes (a dead voice process that was never restarted, a wrong badge after a failed GPU start, two copies of the model during a switch) are gone.

## Considered Options

- **Keep the CPU fallback but drop battery switching.** Rejected: the goal was to remove the CPU path entirely, and a CPU fallback alone would still need the device-switching code and its badge states.
- **Keep the voice in a child process for crash isolation.** Rejected: the Speech server is already a separate process that any client restarts on demand, so a second layer of processes adds supervision without adding recovery.
