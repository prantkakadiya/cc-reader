# Watch Transcript files instead of using the Stop hook for output

cc-reader learns about Claude's output by watching each Session's Transcript file, not from Claude Code's Stop hook. The Stop hook fires only once per turn, so it cannot deliver the narration Claude writes between tool calls; the Transcript receives each finished text block as it happens. Hooks are still used for what the Transcript does not record: Session start/end and Permission alerts.

## Consequences

The Transcript format is internal to Claude Code and may change between versions. All knowledge of it is confined to the Transcript reader module so a format change is a one-module fix.
