# cc-reader: Spec

Terms in **bold** are defined in `GLOSSARY.md`.

## Problem Statement

When I work with Claude Code, its output scrolls past in a terminal and I have to read all of it on screen. I can't follow along while looking at something else, and if I lose my place I have to scroll back and hunt for it. When several Sessions run at once in different terminals, I can't tell which one just said something. Built-in options either read nothing aloud or only beep when a turn ends. Nothing lets me hear Claude's output as it streams, see exactly which word is being spoken, and jump to any line or word with one click.

My code and my conversations are private, and I plan to publish this tool publicly on GitHub, so it must not send my text anywhere, leave permanent logs on my machine, or contain any of my personal details in the repository.

## Solution

**cc-reader** is a local web app that starts by itself when I open a Claude Code **Session** and shuts down when no Sessions are left and no page is open. It watches each Session's **Transcript**, turns Claude's output into a **Document** of **Blocks** and **Lines**, and shows it in a browser tab with one tab per running Session.

It reads Claude's prose aloud with a natural offline voice (Kokoro) on an NVIDIA GPU, and highlights the current Line and word as they're spoken. I can click any Line to hear it, or any word to start from that word. I can pause, stop, change speed, and choose **One-line mode** or **Entire mode**.

- **New output** is added to the end and never cuts off what's playing. **Live playback** follows new output into whichever Session produced it, after the current Line finishes.
- **Things I click** play to the end without being moved elsewhere.
- **Code, tables and tool calls** are shown but not read automatically.
- **Subagent runs** are listed in a sidebar, and I can open and play any of them.
- **Permission alerts** flash the Session's tab and show a desktop notification, but are never spoken.

Audio is cached on disk so no Line is ever made twice, within limits I can see and clear. Logs live only in memory and disappear when the app stops.

The voice itself is a separate **Speech server** (cc-speech) that other programs on my computer can use too: they send text and get back audio with word timings. cc-reader starts it when needed, and it stops by itself after a while unused.

## User Stories

### Starting, stopping and sessions

1. As a Claude Code user, I want cc-reader to start automatically when I open a Session, so that I never have to remember to launch it.
2. As a Claude Code user, I want a browser tab to open only if no cc-reader tab is already open, so that opening several Sessions doesn't pile up tabs.
3. As a Claude Code user, I want cc-reader to shut down by itself 60 seconds after the last Session closes (once no cc-reader tab is open), and the voice 10 minutes after it was last asked to speak, so that neither keeps using memory or the GPU when I'm not working.
3a. As a Claude Code user, I want a new Session to reuse the cc-reader tab I already have instead of opening another, so that tabs don't pile up. An open tab keeps the server running, and a tab cc-reader opens closes itself if one is already open.
4. As a Claude Code user, I want restarting a Session (such as `claude -c`) within that 60 seconds to keep cc-reader running, so that the voice model isn't reloaded for nothing.
5. As a Claude Code user, I want a tab for every Session currently running in a terminal, so that I can see all my live work in one place.
6. As a Claude Code user, I want a Session to disappear from the tabs when its terminal is closed, even if Claude Code didn't get to report its end, so that the tabs never show dead Sessions.
7. As a Claude Code user, I want the tab of the Session that produced output most recently to be selected by default, so that I land on what's happening now.
8. As a Claude Code user, I want each tab labelled with its project name, so that I can tell Sessions apart.
9. As a Claude Code user, I want a "new" dot on a tab that has unread output, so that I know where something happened while I was listening elsewhere.
10. As a Claude Code user, I want the app to keep working if Claude Code's hooks fire while the app is down, without slowing Claude Code, so that cc-reader can never get in the way of my work.

### The Document

11. As a reader, I want Claude's prose shown as formatted markdown, so that it looks like what Claude wrote.
12. As a reader, I want each sentence, list item, heading and table row to be its own Line, so that clicking and highlighting work at a size that makes sense.
13. As a reader, I want the Line currently being spoken to be highlighted, so that I can see where the voice is.
14. As a reader, I want the word currently being spoken to be highlighted inside that Line, so that I can follow along word by word.
15. As a reader, I want the page to scroll to keep the current Line visible, so that I don't lose the highlight.
16. As a reader, I want code and bash blocks shown in full but never spoken, so that I can see them without listening to symbols.
17. As a reader, I want inline code such as a filename spoken as written, so that sentences still make sense.
18. As a reader, I want only a link's text spoken, never its URL, so that I don't hear long addresses read out.
19. As a reader, I want emoji and decorative symbols skipped in speech, so that the voice doesn't read their names aloud.
20. As a reader, I want tables shown but skipped by automatic reading, so that long tables don't take over the audio.
21. As a reader, I want a "Read table" button on each table that reads the whole table row by row as "column: value" pairs, so that I can hear a table when I want to.
22. As a reader, I want to click a single table row to hear just that row, so that I can check one value.
23. As a reader, I want each tool call shown as a small label (such as "Ran: npm test") that I can expand to see its details, so that I know what Claude did without it being read aloud.
24. As a reader, I want my own prompts shown as dividers between turns but not spoken, so that I can see where each turn began.
25. As a reader, I want Claude's thinking hidden, so that the Document shows only what Claude said.
26. As a reader, I want the whole history of a Session shown when I open its tab, so that I can scroll back through earlier output.
27. As a reader, I want no audio made for history until I click it, so that opening an old Session doesn't make the GPU work through hours of output.
28. As a reader, I want Claude's output to appear as each piece is written, not only when the turn ends, so that I hear the narration between tool calls.

### Playback

29. As a listener, I want to click "Start" once when the page loads, so that the browser allows sound.
30. As a listener, I want to click any Line and hear it, stopping whatever was playing, so that I can jump around instantly.
31. As a listener, I want to click any word and have playback start from that word, so that I don't have to hear the whole Line again.
32. As a listener, I want One-line mode, where playback stops after the Line I started, so that I can check single sentences.
33. As a listener, I want Entire mode, where playback continues to the end of the Document and on into new Lines as they arrive, so that I can listen hands-free.
34. As a listener, I want pause and resume, so that I can stop briefly without losing my place.
35. As a listener, I want stop, so that I can end playback entirely.
36. As a listener, I want speed control from 0.5× to 2.5× in steps of 0.1 that takes effect immediately, so that I can listen faster or slower without waiting.
37. As a listener, I want new output to be added to the end without interrupting the current audio, so that I never hear a sentence cut off.
38. As a listener, I want a Follow toggle that, when off, shows new Lines without playing them, so that I can keep reading quietly while Claude works.
39. As a listener, I want a "Jump to latest" control that skips unheard Lines and goes to the newest output, so that I can catch up after a long stretch.
40. As a listener, I want Live playback to move to another Session when that Session produces new output, after the current Line finishes, so that I always hear the latest activity.
41. As a listener, I want anything I started by clicking (Chosen playback) to play to its end without being moved, so that my choices are respected.
42. As a listener, I want Live playback to resume when Chosen playback ends, or when I press "Jump to latest", so that I return to following new output naturally.
43. As a listener, I want there to be no gaps between Lines in Entire mode, so that listening feels continuous.
44. As a listener, I want to choose the Voice from a list of English voices, with `af_heart` as the default, so that I can pick one I like.
45. As a listener, I want my Voice, speed, mode and Follow setting remembered in the browser, so that I don't set them every time.

### Keyboard and media keys

46. As a keyboard user, I want Space to pause and resume, so that the most common action is one key.
47. As a keyboard user, I want Esc to stop, so that I can silence it instantly.
48. As a keyboard user, I want ↑ and ↓ to move to the previous or next Line, so that I can step through the Document.
49. As a keyboard user, I want − and + to change speed, so that I can adjust without the mouse.
50. As a keyboard user, I want F to toggle Follow and L to jump to latest, so that both are one key away.
51. As a keyboard user, I want [ and ] to switch to the previous or next Session tab, so that I can move between Sessions quickly.
52. As a keyboard user, I want these shortcuts to work only while the cc-reader tab is focused, so that they never interfere with other programs.
53. As a listener, I want my keyboard's play/pause, next and previous media keys to control cc-reader from any window, so that I can control it without switching to the browser.

### Subagents

54. As a reader, I want a right sidebar listing the Subagent runs in the current Session, each with its type, task and status (running or done), so that I can see what Claude delegated.
55. As a reader, I want to press ▶ on a Subagent run to open its conversation in the main panel and start reading it from the first Line, so that I can hear what the subagent did.
56. As a reader, I want a Subagent run's conversation shown the same way as the main conversation, with the same highlighting, clicking and modes, so that there's nothing new to learn.
57. As a reader, I want a "← Back to main" link while viewing a Subagent run, so that I can return easily.
58. As a reader, I want a Subagent run that is still running to update live in that view, so that I can follow it as it works.
59. As a reader, I want Subagent runs not to appear in the main Document, so that the main conversation stays focused on Claude's own replies.

### Permission alerts

60. As a Claude Code user, I want a Session's tab to flash when it needs my permission, so that I notice it is waiting.
61. As a Claude Code user, I want a desktop notification saying "<project> needs your permission", so that I notice even when the browser is hidden.
62. As a listener, I want Permission alerts never to be spoken or to interrupt audio, so that listening is never broken up.

### Voice engine, cache and status

63. As a user with an NVIDIA GPU, I want the voice model to run on it, so that Lines are generated fast.
64. As a user, I want the voice to recover by itself if the GPU fails or runs out of memory: the Line that failed is skipped and the next one starts a fresh voice, so that reading continues. There is no CPU mode (ADR 0006).
65. As a user, I want the bottom bar to always show the voice's state (🟢 GPU, ⏳ loading, ⚪ idle, 🔴 error with the reason), so that I know what's happening.
65b. As a user, I want to turn cc-reader off for a while (`cc-reader off` or a Turn off button) and back on (`cc-reader on`), so that it frees all its memory and Claude Code doesn't start it again until I want it. A reboot turns it back on.
66. As a user, I want generated audio saved so the same Line in the same Voice is never generated twice, even after a restart, so that replaying is instant.
67. As a user, I want changing speed never to require new audio, so that speed changes are instant and free.
68. As a user, I want the saved audio limited to 500 MB, deleting the oldest first, and anything older than 14 days deleted, so that it never fills my disk.
69. As a user, I want the bottom bar to show cache size (such as "Cache: 42 MB / 500 MB") and the GPU memory the model uses, so that I can see what cc-reader costs.
70. As a user, I want a "Clear cache" button, so that I can delete all saved audio whenever I want.
70a. As the author of another app on my computer, I want to send text to the same voice and get back audio (Opus or WAV) with each word's start and end time, so that my app can speak without loading its own model.
70b. As the author of another app, I want to start the voice with one command (`cc-speech start`) or have the Python client start it for me, so that I don't depend on cc-reader or a Claude Code Session being open.
70c. As a user, I want the voice to stop by itself after 10 minutes without being asked to speak (configurable, or never), and the next request to start it again, so that it frees about 2 GB of RAM and the graphics card when nothing uses it.
70d. As a user, I want web pages open in my browser to be unable to use the voice, so that a website can't make my computer speak or keep the GPU busy.

### Logs and privacy

71. As a user, I want a collapsible Logs panel showing recent events, including which device the model is on and why it moved, so that I can understand what cc-reader is doing.
72. As a user, I want logs kept only in memory and gone when the app stops, with nothing written to log files or the system journal, so that no permanent record of my work is left on my computer.
73. As a user, I want cc-reader to accept connections only from my own computer, so that no one on my network can read my Transcripts.
74. As a user, I want my text never sent to any online service, so that my code stays private.
75. As someone publishing this repo, I want no personal paths, usernames, emails, Transcripts, audio, models or logs in the repository, so that publishing it reveals nothing about me.
76. As someone publishing this repo, I want personal settings kept in a gitignored local config file, so that I can customise it without committing private details.
77. As someone publishing this repo, I want a README that explains setup, including installing the hooks, with example hook settings that contain no personal paths, so that others can use it too.

### Benchmark (separate tool)

78. As a curious user, I want a separate command-line benchmark that runs the same voice model on an NVIDIA GPU, an Intel integrated GPU and the CPU, so that I can compare them fairly.
79. As a curious user, I want it to print a table of load time, speed ratio and memory for each device, so that I can read the results at a glance.
80. As a curious user, I want to benchmark my own text with an option, or use a fixed English paragraph by default, so that results are repeatable.
81. As a curious user, I want a device that can't run (for example, the Intel driver isn't installed) to show the reason in its row instead of crashing, so that the other results still appear.

## Implementation Decisions

### Shape

- A Python 3.12 server (FastAPI, managed by `uv`), plus a plain HTML/CSS/JS page with no build step. The server only accepts connections from `127.0.0.1`, on port 8765 by default (configurable).
- Updates to the Document go to the page over a WebSocket; Clips are served over HTTP.
- The app learns about new output by **watching Transcript files**, not from Claude Code's turn-end hook. Claude Code writes each finished text block to the Transcript as it happens, but the turn-end hook only fires once per turn, which can't support streaming.
- Claude Code hooks are used for three things only: telling the server a Session started (starting the server and opening a tab if needed), telling it a Session ended, and forwarding Permission alerts. Hooks fail silently within about 1 second if the server can't be reached.

### Modules

**Transcript reader**
- **Input:** the lines appended to one Transcript.
- **Output:** the Document (Blocks, and the Lines inside Readable Blocks). Each Line carries its display text, its spoken text, and the character position of each word within the spoken text.
- **Hides:**
  - The many kinds of Transcript entries, keeping only Claude's text, tool calls, the user's prompts and Subagent run references.
  - Markdown parsing and sentence splitting.
  - The spoken-text rules: inline code spoken as written, link text only, emoji and symbols removed, table rows as "column: value" pairs.
  - Lines that are only partly written when read.
- **Reading new text:** takes in only the new Transcript lines and returns only the new Blocks, so long Transcripts are never re-read in full.
- **Files:** reads a Transcript file as it grows (a character split between two reads is joined, a replaced file starts over) and finds a Session's Subagent runs and their Transcripts.
- **Used for:** both Sessions and Subagent runs.

The voice lives in its own package and process, the **Speech server** (cc-speech, ADR 0005). Everything else below is cc-reader, which never imports PyTorch.

**Speech server (cc-speech)**
- **Interface:** a local HTTP interface for any program: `POST /v1/speech` turns text in a Voice into a Clip (Opus or WAV, plus one start/end time per word); it also lists Voices, reports status (cache size, GPU memory, the GPU's name, or why the voice isn't available), returns its in-memory log, clears the cache, and stops on request. A standard-library Python client and a `cc-speech` command (`start`, `stop`, `status`, `say`, `serve`) sit on top of it.
- **Who may call it:** only `127.0.0.1`, no web page origins, JSON bodies only.
- **Lifetime:** started by whichever client needs it; it takes its port before loading anything, so two can't load the model at once. It stops after 10 minutes without a speech request that worked (configurable; 0 = never), freeing the graphics card. If the card fails while speaking, it answers 503 and stops at once; the next request starts a fresh one.

**Speech (inside the Speech server)**
- **Interface:** produce the Clip for a piece of text in a given Voice; report stats (cache size, GPU memory, the GPU's name); clear the cache. It says when the engine is broken and only a fresh process can bring it back.
- **Engine slot:** the voice engine plugs in at an internal seam with two adapters:
  - the official `kokoro` package (English, word timings built in), on CUDA only (ADR 0006);
  - a fake engine for tests, returning silent audio with predictable word timings.
- **Hides:**
  - Matching the model's word timings to the Line's words.
  - Encoding audio as Opus.
  - The disk cache: one file per text and Voice, cap of 500 MB with oldest deleted first, 14-day age limit, stored in the user's cache directory (`cc-speech`), outside the repo.

**Session registry**
- **Interface:** register a Session (id, Transcript location, project folder, process id), unregister it, list running Sessions.
- **Hides:**
  - The regular check that each Session's process is still alive.
  - The "last output" ordering of Sessions.
  - The 60-second shutdown timer once no Sessions remain.
- **For tests:** the clock and the "is this process alive" check are passed in.

**Server**
- Connects the modules over HTTP and WebSocket: hook requests, Document updates per Session and per Subagent run, Clips, stats, clearing the cache, and the in-memory log (last 500 lines).
- Makes every doc key (`s:<session>`, `a:<session>:<agent>`) and sends Sessions and Subagent runs with theirs; the page never builds one. The page says which Document it shows (`view`), and a Subagent run is followed only while a page shows it. Only keys the server sent can be opened.
- Reads Transcript files through the Transcript reader, which also knows where Subagent runs are kept.

**Speech link (inside cc-reader)**
- **Interface:** start, speak a Line in a Voice, the Voice list, the last known status, refresh, clear the cache, close.
- **Hides:** starting the Speech server and starting it again after an idle stop; noticing it stopped; asking for the Voice list again if the first answer was missed; copying its log lines into cc-reader's log once each; cutting text to what it accepts; and, after Turn off, never starting it again, even for a Line already on its way.
- **Seam:** reaches the Speech server through a small port with two adapters (the HTTP client in production, a fake in tests).
- Started from a hook, it runs in the background with its output discarded, so nothing reaches the system journal.
- Knows whether a page is connected, so the start hook only opens a tab when none is.

**Player logic (browser)**
- A pure state function: (state, event) → (new state, commands).
- **Events:** new Lines, Clip ended, Line or word clicked, table or Subagent run played, key pressed, mode/Follow/speed changed, output in another Session.
- **Commands:**
  - play a Clip from a point in time;
  - prepare upcoming Clips, 3 Lines ahead;
  - highlight a Line and word;
  - switch tab;
  - mark a tab as having new output;
  - stop.
- **Rules it owns:**
  - One-line and Entire modes, and Follow.
  - Live vs. Chosen playback: Chosen playback is never moved; Live playback moves Sessions only after the current Line ends.
  - Jump to latest.
  - Skipping non-Readable Blocks.
- **Around it:** a thin browser layer performs the commands (audio element with pitch kept when speed changes, DOM highlighting, media session handlers) and feeds events back in.

**Hook script**
- Deliberately thin: makes sure the server is running and forwards the event. What Claude Code's payload means (which event, whether a notification is a Permission alert) is read in one tested function; the server never sees Claude Code's hook format.

### Behaviour details

- Word highlighting uses the Clip's word timings scaled by the current playback speed. Starting from a clicked word means playing the Line's Clip from that word's start time.
- Speed changes the browser's playback rate (with pitch kept), never generating new audio. Changing Voice does require new Clips.
- Auto-switching between Sessions only happens during Live playback, and only after the current Line finishes. The Session left behind keeps its unread marker.
- Media keys (play/pause, next/previous Line) are wired through the browser's media session. All other shortcuts work only while the tab is focused. No global shortcuts are registered with the desktop.
- Permission alerts flash the tab and raise a desktop notification. They never produce audio.
- Personal settings are read from a gitignored local config file. Every path is derived from the home directory or environment, never hardcoded.

### Benchmark

- A separate tool in its own folder, with its own environments, sharing no code with the app.
- It runs the ONNX export of Kokoro on all three devices (ONNX Runtime with CUDA, ONNX Runtime with OpenVINO for the Intel iGPU, and plain CPU), so the same model is compared everywhere.
- The CUDA and OpenVINO builds of ONNX Runtime can't be installed together, so each device runs in its own environment.

## Testing Decisions

- **What makes a good test:** it checks behaviour visible through a module's interface (what the page would receive, which commands the player issues), never internal helpers or private state. Tests should survive refactoring the internals.
- **Seam 1, the Server's HTTP/WebSocket interface (main seam):**
  - **Setup:** each test starts the real server with a fake Speech server, an injected clock and process check, and sample Transcript files in a temporary folder.
  - **Covers:**
    - Session register and unregister, and detecting dead Sessions.
    - The shutdown timer.
    - Document updates pushed as Transcript lines are appended, including Subagent runs.
    - Clips passed through from the Speech server, its idle stop and restart, its log lines, stats and clear.
    - Permission alerts, logs, and only accepting local connections.
- **Seam 2, the Transcript reader directly:**
  - **Covers:** the many rule cases, each with a sample Transcript snippet or markdown input and the expected Blocks, Lines and spoken text:
    - which entry types are kept;
    - sentence splitting;
    - inline code, links, emoji;
    - tables, code blocks, tool labels;
    - Lines only partly written when read;
    - reading only new text.
  - **Sample Transcripts:** written by hand to match the real format, and free of any personal content.
- **Seam 3, Player logic with Node's built-in test runner:**
  - **Method:** feed events, check the commands returned.
  - **Covers:**
    - modes and Follow;
    - Live vs. Chosen playback;
    - switching Sessions after the current Line;
    - clicking a word;
    - preparing Clips ahead;
    - Jump to latest;
    - skipping code and tables;
    - Read table;
    - playing Subagent runs.
  - No browser and no build step.
- **Seam 4, the Speech server's HTTP interface:**
  - **Setup:** the real server with the fake engine and an injected clock; the Python client is also run against it over real HTTP on a free port.
  - **Covers:** Clips in Opus and WAV with one timing per word, caching (a repeated request doesn't call the engine), bad requests, refusing other hosts, web pages and non-JSON bodies, the idle stop, the log, stop, and the client's errors.
  - Also: a broken graphics card gives a 503 and stops the server; failed requests don't keep it running; a voice that failed to load says why.
  - The Speech module (cache limits, word alignment) has its own tests next to it.
- **Kokoro engine test:** one small test against the real model, skipped unless a GPU is present. It checks that real audio comes back with word timings that cover the text in order, and that a simulated out-of-memory error is reported as a broken engine.
- **Checked by hand:** visual highlighting, scrolling, audio playback, the media keys, and the desktop notification.
- **Prior art:** none yet. This is a new project, and these tests set the pattern.

## Out of Scope

- Languages other than English.
- Choosing a device inside the app; device comparison lives only in the separate benchmark.
- Global desktop shortcuts and editing desktop settings.
- Speaking Permission alerts.
- Reading Claude's thinking, tool outputs, or code aloud.
- Generating audio for a Session's history ahead of time.
- Any online text-to-speech service, or sending text off the machine.
- Remote access from other devices.
- Auto-start at login (systemd), or packages for PyPI or Linux distributions (it installs with `uv tool install`).
- Support for operating systems other than Linux (others may work, but aren't targeted).

## Further Notes

- **Unverified facts that could change the build:**
  - The Transcript format is Claude Code's internal format and could change between versions; that risk is contained in the Transcript reader.
  - Whether the Intel iGPU works through OpenVINO hasn't been tested on every system. It needs Intel's compute runtime installed, and it only affects the benchmark.
- **Hook installation:** the app's hooks are added to the user's Claude Code settings. The repo ships an example settings file with no personal paths.
- **Before publishing:** scan the repo for personal paths, usernames and emails, and use a GitHub noreply address for commits.
