# cc-reader

> **Alpha (0.1.0a1).** It works day to day, but behaviour and settings may still change between versions.

Hear Claude Code's output read aloud as it arrives, with the current line and word highlighted. Click any line to hear it, or any word to start from there.

- **Offline voice.** It uses [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) on your NVIDIA GPU. Your text never leaves your machine.
- **Starts and stops by itself.** Claude Code hooks start it when you open a session. It shuts down 60 seconds after the last session closes once no cc-reader tab is open; while a tab is open it keeps running (about 100 MB), so the next session reuses that tab instead of opening another.
- **One tab per running session.** New output plays live and switches tabs after the current sentence. Anything you clicked plays to the end without being moved.
- **Code and tables are shown but not read.** Tables have a "Read table" button. Tool calls appear as small labels you can expand.
- **Subagents are listed in a sidebar.** Press ▶ to open one and hear it.
- **No permanent traces.** Logs are kept in memory only. Audio is cached in `~/.cache/cc-speech`, capped at 500 MB and kept for at most 14 days, and you can clear it from the page.
- **The voice works for other apps too.** It runs as a separate local speech server, [cc-speech](packages/cc-speech/README.md). Any program on your computer can send it text and get back audio with word timings. It stops by itself after 10 minutes unused.

See [SPEC.md](SPEC.md) for the full behaviour, [GLOSSARY.md](GLOSSARY.md) for the vocabulary, and [docs/adr](docs/adr) for why things are the way they are.

## Requirements

- Linux and [uv](https://docs.astral.sh/uv/). uv fetches Python 3.12 by itself if you don't have it.
- An NVIDIA GPU with CUDA. The voice runs only there; there is no CPU mode. It lets go of the card 10 minutes after the last Line, or at once with `cc-reader off`.
- A modern browser.
- `espeak-ng`, used by Kokoro for unusual words: `sudo apt install espeak-ng`, `sudo dnf install espeak-ng`, or your distribution's equivalent.
- Optional: `notify-send` for desktop notifications when Claude needs your permission.

## Install

```bash
uv tool install git+https://github.com/prantkakadiya/cc-reader --with-executables-from cc-speech
cc-reader install-hooks   # adds four hooks to ~/.claude/settings.json (it makes a backup first)
```

This installs the `cc-reader` and `cc-speech` commands in their own environment (PyTorch and Kokoro, about 2.5 GB to download the first time), so you can run them from any folder. If your shell can't find them, run `uv tool update-shell` once and open a new terminal.

The next time you start `claude`, cc-reader starts in the background and opens a browser tab. Click **Start listening** once, because browsers need one click before they'll play sound. The voice model downloads on first use (about 330 MB).

| To... | Run |
|---|---|
| update | `uv tool upgrade cc-reader` |
| run it in the foreground with its log printed (useful when something seems wrong) | `cc-reader serve` |
| remove the hooks | `cc-reader uninstall-hooks` |
| uninstall completely | `cc-reader uninstall-hooks && uv tool uninstall cc-reader`, then optionally delete `~/.cache/cc-speech` (cached audio) and `~/.config/cc-reader` |

If you'd rather add the hooks by hand, [examples/claude-settings.json](examples/claude-settings.json) shows what gets installed.

## Using it

| Key | Action |
|---|---|
| `Space` | pause / resume |
| `Esc` | stop |
| `↑` / `↓` | previous / next line |
| `−` / `+` | slower / faster (0.5× to 2.5×) |
| `F` | Follow on/off (when off, new output is shown but not read) |
| `L` | jump to the latest output |
| `[` / `]` | previous / next session tab |

These keys only work while the cc-reader tab is focused. Your keyboard's play/pause, next and previous media keys work from any window.

### Turning it off for a while

```bash
cc-reader off   # stops the server and the speech server, freeing about 2 GB of RAM and the GPU memory
cc-reader on    # turns it back on; it starts with your next prompt in Claude Code
```

The **Turn off** button on the page does the same as `cc-reader off`. Turning off also stops the speech server, even if another app was using it; that app starts it again the next time it needs it. While off, the hooks do nothing, so new sessions and prompts don't start it. The "off" setting is kept in memory only (`$XDG_RUNTIME_DIR`), so a reboot turns cc-reader back on. Your Claude Code settings aren't touched.

**Entire** mode keeps reading line after line, including new output as it arrives. **One line** mode reads the line you clicked and stops.

## Settings

Copy [config.example.toml](config.example.toml) to `~/.config/cc-reader/config.toml` to change the port, default voice, shutdown delay, or where the speech server listens. The speech server's own settings (cache limits, idle time) are set through cc-speech, for example `CC_SPEECH_IDLE_MINUTES=30`: see [packages/cc-speech/README.md](packages/cc-speech/README.md).

## Using the voice from other apps

The voice is a separate local speech server, **cc-speech** ([packages/cc-speech](packages/cc-speech/README.md)). Any program on this computer can send it text and get back audio plus the start and end time of every word. cc-reader is just one of its clients.

**Good to know**
- It listens on `127.0.0.1:8766` (this computer only) and needs an NVIDIA GPU; there is no CPU mode.
- Any client starts it when needed. The first request after a start waits a few seconds while the model loads.
- It stops by itself after 10 minutes without a speech request, freeing about 2 GB of RAM and the graphics card. `cc-reader off` also stops it.
- If the graphics card fails while speaking, that request gets a 503 and the server stops; the next request starts a fresh one.
- Audio is cached in `~/.cache/cc-speech` (500 MB, 14 days), so the same text in the same Voice is made once.

### From the shell

```bash
cc-speech start                                   # start it in the background if it isn't running
cc-speech status                                  # GPU, memory, cache size
cc-speech say "Hello there." -o hello.wav         # WAV (starts the server if needed)
cc-speech say "Hello there." -o hello.ogg --words # Opus, and print the word timings
cc-speech stop                                    # stop it now
cc-speech serve                                   # run it in the foreground, printing its log
```

To get only the speech server, without cc-reader: `uv tool install "git+https://github.com/prantkakadiya/cc-reader#subdirectory=packages/cc-speech"`.

### Over HTTP, from any language

Send JSON to `POST /v1/speech`. The answer holds the audio as base64:

```bash
curl -s http://127.0.0.1:8766/v1/speech \
  -H 'content-type: application/json' \
  -d '{"text": "Hello there.", "voice": "af_heart", "format": "wav"}' \
  | jq -r .audio | base64 -d > hello.wav
```

```json
{"audio": "<base64>", "format": "wav", "mime": "audio/wav", "voice": "af_heart",
 "words": [[0.3, 0.68], [0.68, 1.15]], "duration": 1.5}
```

- `text` is required (up to 5000 characters). `voice` is optional (default `af_heart`; `GET /v1/voices` lists them). `format` is `opus` (default) or `wav`.
- `words` has one `[start, end]` pair, in seconds, per whitespace-separated word of `text`: use it to highlight words while the audio plays.
- Rules: the Host must be `127.0.0.1:8766` or `localhost:8766`, there must be no `Origin` header (so web pages can't use it), and POST bodies must be `application/json`. Ordinary programs meet all three without trying.
- HTTP doesn't start the server for you: run `cc-speech start` first, or use the Python client below.
- Errors: 400 (empty text, unknown Voice or format), 413 (text too long), 503 (no GPU, or the card failed).

Other requests: `GET /v1/status`, `GET /v1/voices`, `GET /v1/logs`, `POST /v1/cache/clear`, `POST /v1/stop`, `GET /v1/health`.

### From Python

The client uses only the standard library (importing it doesn't load PyTorch) and starts the server if it isn't running:

```python
from cc_speech.client import SpeechClient, SpeechError

speech = SpeechClient()                       # http://127.0.0.1:8766
try:
    r = speech.speak("Hello there.", voice="af_heart", format="wav")
except SpeechError as e:
    print("no voice:", e, e.status)           # status is None when it couldn't be reached
else:
    open("hello.wav", "wb").write(r.audio)
    print(r.words, r.duration)
```

To use it from another project, add the package to that project's environment: `uv add "cc-speech @ git+https://github.com/prantkakadiya/cc-reader#subdirectory=packages/cc-speech"`, or `pip install "git+https://github.com/prantkakadiya/cc-reader#subdirectory=packages/cc-speech"`.

### Settings

Pass options to `cc-speech start` or `serve` (`--port`, `--voice`, `--idle-minutes` with 0 = never stop, `--cache-dir`, `--cache-max-mb`, `--cache-max-days`), or set them in the environment: `CC_SPEECH_PORT`, `CC_SPEECH_IDLE_MINUTES`, `CC_SPEECH_CACHE_MAX_MB`, `CC_SPEECH_CACHE_MAX_DAYS`. Clients, cc-reader included, find the server at `CC_SPEECH_URL`, else `http://127.0.0.1:$CC_SPEECH_PORT`, else port 8766.

The full reference is in [packages/cc-speech/README.md](packages/cc-speech/README.md).

## Privacy

- The server only accepts connections from `127.0.0.1`. It rejects other `Host` headers and other page origins, so websites open in your browser can't read your transcripts through it.
- Nothing is sent anywhere. The only network access is the one-time model download from Hugging Face.
- No log files are written. In the background, the server's output is discarded so nothing reaches the system journal.
- Cached audio of your sessions lives in `~/.cache/cc-speech`, readable only by you. Use **Clear cache** on the page to delete it.
- The speech server also only accepts connections from `127.0.0.1`, and it refuses any request that comes from a web page, so websites can't make your computer speak.

## Development

```bash
git clone https://github.com/prantkakadiya/cc-reader && cd cc-reader
uv sync                       # the project's own environment, with the exact versions in uv.lock
uv run cc-reader install-hooks   # optional: point the hooks at this checkout instead of the installed tool
uv run pytest                 # Python tests (no GPU needed)
uv run pytest -m gpu          # also run the real Kokoro test on your GPU
node --test web-tests/*.mjs   # browser playback rules
```

Tests check behaviour in five places:
- cc-reader's HTTP/WebSocket interface, with a fake speech server;
- the Transcript reader;
- the Player logic;
- the speech server's HTTP interface and client, with a fake voice (in `packages/cc-speech/tests`);
- one real-voice test that only runs with a GPU.

## Benchmark (separate tool)

Compares the same Kokoro ONNX model on an NVIDIA GPU, an Intel integrated GPU and the CPU. Each device runs in its own throwaway environment.

```bash
uv run python bench/bench.py
uv run python bench/bench.py --text my.txt --devices cuda,cpu
```

The Intel GPU needs Intel's compute runtime (the `intel-compute-runtime` package). Even with it, Kokoro doesn't run on Intel's GPU plugin as of OpenVINO 2025.4: the model resizes 3-D tensors, which the plugin doesn't support. In testing, rewriting the model to work around this ran far slower than real time on an integrated GPU and produced wrong audio, so the row reports the incompatibility instead.

## License

[Apache-2.0](LICENSE). The Kokoro voice model is also Apache-2.0.
