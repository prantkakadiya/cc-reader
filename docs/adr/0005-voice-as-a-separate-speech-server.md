# The voice is a separate speech server that other apps can use

Other programs on the same computer should be able to turn text into speech with the same voice, so the Kokoro engine and the Clip cache moved out of cc-reader into their own package and local HTTP server, cc-speech. cc-reader is now one client of it: the reader's server never imports PyTorch, starts the speech server when it isn't running, and passes Clips through to the page. Because several apps may share it, the speech server stops itself after a period without speech requests (10 minutes by default) instead of stopping with cc-reader; `cc-reader off` still stops it at once. The costs are an extra local hop per Clip, a few seconds of model loading for the first Line after an idle stop, and memory held for up to the idle period after the last Session closes instead of 60 seconds.

## Considered Options

- **Keep the voice inside cc-reader and add a public endpoint to it.** Rejected: other apps would have to start the whole reader (hooks, Transcript watching) to get a voice, and the reader's page-facing security rules don't fit programs.
- **Stop the speech server when cc-reader shuts down.** Rejected: other apps would lose their voice whenever no Claude Code Session is open.
- **Let the page fetch Clips from the speech server directly.** Rejected: the speech server would have to accept a web page's origin, which is exactly what keeps websites in the browser from using it. cc-reader passes Clips through instead.
