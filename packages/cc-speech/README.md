# cc-speech

> **Alpha (0.1.0a1).** It works day to day, but behaviour and settings may still change between versions.

A local text-to-speech server. Any program on your computer sends it text and gets back audio, plus when each word starts and ends. It runs [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) on your NVIDIA GPU, which it needs: there is no CPU mode. Nothing leaves your machine.

cc-reader uses it to read Claude Code aloud, but it doesn't depend on cc-reader.

- **Starts when asked, stops when idle.** Any client can start it. After 10 minutes without a speech request it stops by itself, freeing about 2 GB of RAM and the graphics card.
- **Recovers by restarting.** If the graphics card fails while speaking, that request gets a 503 and the server stops; the next request starts a fresh one.
- **Caches what it says.** The same text in the same Voice is generated once. Cached audio lives in `~/.cache/cc-speech` (500 MB cap, 14 days).
- **This computer only.** It listens on `127.0.0.1:8766`. Web pages open in your browser can't use it.

## Install

```bash
uv tool install "git+https://github.com/prantkakadiya/cc-reader#subdirectory=packages/cc-speech"   # the cc-speech command, from any folder
```

It needs `espeak-ng` (`sudo apt install espeak-ng` or `sudo dnf install espeak-ng`). Installing cc-reader installs cc-speech too.

## Starting and stopping

```bash
cc-speech start      # start it in the background if it isn't running (the model then loads in a few seconds)
cc-speech status     # device, cache size, ...
cc-speech stop       # stop it now
cc-speech serve      # run it in the foreground, printing its log
```

`start` and `serve` accept `--port`, `--voice` (default Voice), `--idle-minutes` (0 = never stop), `--cache-dir`, `--cache-max-mb` and `--cache-max-days`. Defaults can also come from the environment: `CC_SPEECH_PORT`, `CC_SPEECH_IDLE_MINUTES`, `CC_SPEECH_CACHE_MAX_MB`, `CC_SPEECH_CACHE_MAX_DAYS`. Clients find the server at `$CC_SPEECH_URL`, or `http://127.0.0.1:$CC_SPEECH_PORT`.

## From the shell

```bash
cc-speech say "Hello there." -o hello.wav            # starts the server if needed
cc-speech say "Hello there." -o hello.ogg --words    # Opus, and print the word timings
```

## Over HTTP

Every request must use `127.0.0.1:8766` (or `localhost:8766`) as its host, must not carry an `Origin` header, and every POST must send `Content-Type: application/json`. Ordinary programs meet all three without trying.

```bash
curl -s http://127.0.0.1:8766/v1/speech \
  -H 'content-type: application/json' \
  -d '{"text": "Hello there.", "voice": "af_heart", "format": "wav"}'
```

```json
{
  "audio": "<base64>",
  "format": "wav",
  "mime": "audio/wav",
  "voice": "af_heart",
  "words": [[0.0, 0.41], [0.41, 0.93]],
  "duration": 1.25
}
```

`words` has one `[start, end]` pair, in seconds, for each whitespace-separated word of `text`. `format` is `opus` (default, Ogg Opus) or `wav` (16-bit, 24 kHz). If the model is still loading, the request waits for it.

| Request | Answer |
|---|---|
| `POST /v1/speech` `{"text", "voice"?, "format"?}` | the audio and word timings above |
| `GET /v1/voices` | `{"voices": [...], "default": "af_heart"}` |
| `GET /v1/status` | `ready`, `device` (`cuda`/`loading`/`error`), `deviceLabel`, `reason` (while loading or on error), `gpuMemMb`, `cacheBytes`, ... |
| `GET /v1/logs?since=N` | the in-memory log lines after number `N` |
| `POST /v1/cache/clear` | empties the cache, returns the status |
| `POST /v1/stop` | stops the server |
| `GET /v1/health` | `{"ok": true, "service": "cc-speech", "ready": bool}` |

Errors come back as an HTTP status with `{"detail": "..."}`: 400 for empty text, an unknown Voice or an unknown format, 413 for text over 5000 characters, 503 if the voice engine failed to load (for example, no NVIDIA GPU) or the graphics card failed while speaking.

## From Python

Add cc-speech to your program's environment (`uv add "cc-speech @ git+https://github.com/prantkakadiya/cc-reader#subdirectory=packages/cc-speech"` or `pip install "git+https://github.com/prantkakadiya/cc-reader#subdirectory=packages/cc-speech"`), then:

```python
from cc_speech.client import SpeechClient

speech = SpeechClient()                      # http://127.0.0.1:8766
r = speech.speak("Hello there.", voice="af_heart", format="wav")   # starts the server if needed
open("hello.wav", "wb").write(r.audio)
print(r.words, r.duration)
```

The client uses only the standard library, so importing it doesn't load PyTorch.

## Not kept

No log files: the log lives in memory (`/v1/logs`) and is gone when the server stops. Started in the background, its output is discarded.
