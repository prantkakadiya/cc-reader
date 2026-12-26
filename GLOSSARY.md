# cc-reader

A local reader that shows Claude Code's output as it arrives and reads it aloud, highlighting the line and word being spoken.

## Sources

**Session**:
One Claude Code instance currently running in a terminal. A Session that has exited is no longer a Session, even though its Transcript remains.
_Avoid_: conversation, chat, tab

**Transcript**:
The append-only record Claude Code keeps of everything that happens in a Session or Subagent run.
_Avoid_: log, history file, JSONL

**Subagent run**:
One piece of delegated work Claude starts inside a Session, with its own Transcript.
_Avoid_: sidechain, task, child session

**Permission alert**:
The signal that a Session is waiting for the user to approve something. It is shown, never spoken.
_Avoid_: notification, prompt

## What is shown

**Document**:
The readable form of one Transcript: an ordered list of Blocks.
_Avoid_: view, page, feed

**Block**:
One visual unit of a Document: prose, a code block, a table, a tool label, a prompt divider, or a Subagent run reference.
_Avoid_: element, paragraph, message

**Line**:
The smallest unit that is spoken and can be clicked: one sentence of prose, one list item, one heading, or one table row.
_Avoid_: sentence, segment, utterance

**Readable**:
A property of a Block whose Lines are spoken automatically. Prose is Readable; code, tables, tool labels and prompt dividers are not.
_Avoid_: speakable, audible

## Playback

**Clip**:
The spoken audio for one Line, together with when each of its words starts and ends.
_Avoid_: chunk, audio file, utterance

**Voice**:
The named speaker a Clip is spoken in. The same Line in two Voices is two different Clips.
_Avoid_: speaker, model

**Speech server**:
The separate program on this computer that turns text into Clips in a Voice, for cc-reader and any other app that asks. It starts when an app needs it and stops after a while unused.
_Avoid_: TTS service, voice server, engine

**Follow**:
The setting that makes newly arriving Lines play automatically. With Follow off, new Lines are shown but stay silent until clicked.
_Avoid_: mute, auto-play, live mode

**Live playback**:
Playback that is following newly arriving output. Only Live playback can be moved to another Session by new output.
_Avoid_: auto-read, streaming

**Chosen playback**:
Playback the user started by clicking a Line, a word, a table or a Subagent run. It runs to its end and is never moved elsewhere by new output.
_Avoid_: manual playback, replay

**One-line mode**:
The reading mode in which playback stops after the Line it started on.
_Avoid_: single mode

**Entire mode**:
The reading mode in which playback continues Line after Line to the end of the Document, and on into new Lines as they arrive.
_Avoid_: continuous mode, read-all
