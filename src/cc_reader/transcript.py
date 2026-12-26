"""Transcript reader: turns a Claude Code Transcript into a Document.

Interface
---------
``Document()``           an empty Document for one Transcript (Session or Subagent run).
``Document.feed(text)``  give it newly appended Transcript text (may end mid-line);
                         returns the Blocks that are new or changed, in order.
                         The page upserts Blocks by ``id``.
``Document.blocks``      every Block so far, in order.
``Block.to_json()``      the wire shape sent to the page.
``TranscriptFile(path)`` a Transcript on disk, read as it grows: ``.poll()`` returns the
                         new or changed Blocks, ``.doc`` is its Document.
``subagent_runs(session_transcript, session_id) -> [dict]``      a Session's Subagent runs.
``subagent_transcript(session_transcript, session_id, agent_id) -> Path | None``

Every knowledge of Claude Code's Transcript format and every "what gets spoken"
rule lives here (see ADR 0001). A *word* in a Line's ``spoken`` text is a maximal
run of non-whitespace characters; ``tokens`` map display text to word indices.
"""

from __future__ import annotations

import codecs
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt

_md = MarkdownIt("commonmark").enable(["table", "strikethrough"])

# style flags on display tokens
CODE, BOLD, EM, STRIKE, LINK = 1, 2, 4, 8, 16

READABLE_KINDS = {"prose", "heading", "item", "quote"}


@dataclass
class Line:
    id: str
    spoken: str
    # [display_text, word_index (-1 = not a word), flags, href or None]
    tokens: list[list[Any]] = field(default_factory=list)
    cells: list[str] | None = None  # table rows only

    def to_json(self) -> dict:
        d = {"id": self.id, "spoken": self.spoken, "tokens": self.tokens}
        if self.cells is not None:
            d["cells"] = self.cells
        return d


@dataclass
class Block:
    id: str
    kind: str
    lines: list[Line] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    @property
    def readable(self) -> bool:
        return self.kind in READABLE_KINDS

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "readable": self.readable,
            "lines": [ln.to_json() for ln in self.lines],
            **self.extra,
        }


class Document:
    def __init__(self) -> None:
        self.blocks: list[Block] = []
        self._by_id: dict[str, Block] = {}
        self._tool_blocks: dict[str, Block] = {}  # tool_use_id -> tool/subagent Block
        self._partial = ""

    # ---- public -------------------------------------------------------------
    def feed(self, text: str) -> list[Block]:
        data = self._partial + text
        lines = data.split("\n")
        self._partial = lines.pop()  # incomplete trailing line (or "")
        changed: dict[str, Block] = {}
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            for b in self._entry(entry):
                changed[b.id] = b
        order = {b.id: i for i, b in enumerate(self.blocks)}
        return sorted(changed.values(), key=lambda b: order[b.id])

    # ---- entries ------------------------------------------------------------
    def _add(self, block: Block) -> Block:
        if block.id in self._by_id:  # re-fed entry: replace in place
            i = self.blocks.index(self._by_id[block.id])
            self.blocks[i] = block
        else:
            self.blocks.append(block)
        self._by_id[block.id] = block
        return block

    def _entry(self, e: dict) -> list[Block]:
        etype = e.get("type")
        msg = e.get("message")
        if etype not in ("assistant", "user") or not isinstance(msg, dict):
            return []
        uid = str(e.get("uuid") or e.get("timestamp") or len(self.blocks))
        content = msg.get("content")
        if etype == "user":
            return self._user(e, uid, content)
        if not isinstance(content, list):
            return []
        out: list[Block] = []
        for ci, part in enumerate(content):
            if not isinstance(part, dict):
                continue
            ptype = part.get("type")
            bid = f"{uid}:{ci}"
            if ptype == "text":
                out += [self._add(b) for b in markdown_blocks(part.get("text", ""), bid)]
            elif ptype == "tool_use":
                out += self._tool_use(part, bid)
        return out

    def _user(self, e: dict, uid: str, content: Any) -> list[Block]:
        if e.get("isMeta"):
            return []
        if isinstance(content, list):
            out: list[Block] = []
            texts = []
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "tool_result":
                    b = self._tool_result(part, e.get("toolUseResult"))
                    if b:
                        out.append(b)
                elif part.get("type") == "text":
                    texts.append(part.get("text", ""))
            if texts:
                p = self._prompt(uid, "\n".join(texts))
                if p:
                    out.append(p)
            return out
        if isinstance(content, str):
            p = self._prompt(uid, content)
            return [p] if p else []
        return []

    def _prompt(self, uid: str, text: str) -> Block | None:
        text = text.strip()
        m = re.search(r"<command-name>(.*?)</command-name>", text, re.S)
        if m:
            args = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
            text = (m.group(1).strip() + " " + (args.group(1).strip() if args else "")).strip()
        elif text.startswith("<"):
            return None  # system-injected content, not something the user typed
        if not text:
            return None
        return self._add(Block(f"{uid}:prompt", "prompt", extra={"text": text}))

    def _tool_use(self, part: dict, bid: str) -> list[Block]:
        name = str(part.get("name", "tool"))
        inp = part.get("input") if isinstance(part.get("input"), dict) else {}
        tid = str(part.get("id", bid))
        if name == "SubagentHandback":  # a Subagent run's final report
            return [self._add(b) for b in markdown_blocks(str(inp.get("message", "")), bid)]
        if name in ("Agent", "Task"):
            b = Block(bid, "subagent", extra={
                "toolUseId": tid,
                "agentType": inp.get("subagent_type") or "general-purpose",
                "description": inp.get("description") or "",
                "agentId": None,
                "status": "running",
            })
        else:
            b = Block(bid, "tool", extra={
                "name": name,
                "summary": tool_summary(name, inp),
                "detail": _clip_text(json.dumps(inp, indent=2, ensure_ascii=False)),
                "result": None,
            })
        self._tool_blocks[tid] = b
        return [self._add(b)]

    def _tool_result(self, part: dict, tur: Any) -> Block | None:
        b = self._tool_blocks.get(str(part.get("tool_use_id")))
        if not b:
            return None
        if b.kind == "subagent":
            if isinstance(tur, dict):
                b.extra["agentId"] = tur.get("agentId") or b.extra["agentId"]
                if tur.get("status") not in ("async_launched",):
                    b.extra["status"] = "done"
            else:
                b.extra["status"] = "done"
        else:
            b.extra["result"] = _clip_text(_result_text(part.get("content")))
        return b


# ---- tool labels ---------------------------------------------------------------
def tool_summary(name: str, inp: dict) -> str:
    def first(*keys: str) -> str:
        for k in keys:
            v = inp.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip().splitlines()[0][:120]
        return ""

    verbs = {
        "Bash": ("Ran", ("description", "command")),
        "Read": ("Read", ("file_path", "path")),
        "Edit": ("Edited", ("file_path",)),
        "MultiEdit": ("Edited", ("file_path",)),
        "Write": ("Wrote", ("file_path",)),
        "NotebookEdit": ("Edited", ("notebook_path",)),
        "Grep": ("Searched", ("pattern",)),
        "Glob": ("Found files", ("pattern",)),
        "WebFetch": ("Fetched", ("url",)),
        "WebSearch": ("Searched the web", ("query",)),
        "Skill": ("Used skill", ("skill",)),
    }
    verb, keys = verbs.get(name, (name, ("description", "command", "file_path", "query", "subject")))
    arg = first(*keys)
    return f"{verb}: {arg}" if arg else verb


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def _clip_text(s: str, limit: int = 4000) -> str:
    return s if len(s) <= limit else s[:limit] + f"\n… ({len(s) - limit} more characters)"


# ---- markdown -> Blocks --------------------------------------------------------
def markdown_blocks(text: str, bid: str) -> list[Block]:
    tokens = _md.parse(text)
    blocks: list[Block] = []
    list_stack: list[dict] = []  # {"ordered": bool, "n": int}
    item_marker: str | None = None
    item_first_para = False
    quote_depth = 0
    i = 0
    n = 0

    def next_id() -> str:
        nonlocal n
        n += 1
        return f"{bid}:{n}"

    while i < len(tokens):
        t = tokens[i]
        tt = t.type
        if tt in ("bullet_list_open", "ordered_list_open"):
            start = int(t.attrGet("start") or 1) if tt == "ordered_list_open" else 1
            list_stack.append({"ordered": tt == "ordered_list_open", "n": start})
        elif tt in ("bullet_list_close", "ordered_list_close"):
            list_stack.pop()
        elif tt == "list_item_open":
            top = list_stack[-1]
            item_marker = f"{top['n']}." if top["ordered"] else "•"
            top["n"] += 1
            item_first_para = True
        elif tt == "blockquote_open":
            quote_depth += 1
        elif tt == "blockquote_close":
            quote_depth -= 1
        elif tt == "heading_open":
            inline = tokens[i + 1]
            b = Block(next_id(), "heading", extra={"level": int(t.tag[1])})
            b.lines = [_line(f"{b.id}.0", _runs(inline))]
            blocks.append(b)
            i += 2
        elif tt == "paragraph_open":
            inline = tokens[i + 1]
            runs = _runs(inline)
            depth = len(list_stack)
            if depth:
                b = Block(next_id(), "item", extra={
                    "depth": depth,
                    "marker": item_marker if item_first_para else "",
                })
                item_first_para = False
                b.lines = [_line(f"{b.id}.0", runs)]  # a list item is one Line
            else:
                kind = "quote" if quote_depth else "prose"
                b = Block(next_id(), kind)
                b.lines = [_line(f"{b.id}.{k}", r) for k, r in enumerate(_sentences(runs))]
            b.lines = [ln for ln in b.lines if ln.tokens]
            if b.lines:
                blocks.append(b)
            i += 2
        elif tt in ("fence", "code_block"):
            blocks.append(Block(next_id(), "code", extra={
                "lang": (t.info or "").strip().split(" ")[0],
                "text": t.content.rstrip("\n"),
            }))
        elif tt == "html_block":
            blocks.append(Block(next_id(), "code", extra={"lang": "html", "text": t.content.rstrip("\n")}))
        elif tt == "hr":
            blocks.append(Block(next_id(), "rule"))
        elif tt == "table_open":
            j, b = _table(tokens, i, next_id())
            blocks.append(b)
            i = j
        i += 1
    return blocks


def _table(tokens: list, i: int, bid: str) -> tuple[int, Block]:
    header: list[str] = []
    rows: list[list[str]] = []
    row: list[str] | None = None
    in_head = False
    while tokens[i].type != "table_close":
        t = tokens[i]
        if t.type == "thead_open":
            in_head = True
        elif t.type == "thead_close":
            in_head = False
        elif t.type == "tr_open":
            row = []
        elif t.type == "tr_close" and row is not None:
            (header.extend(row) if in_head else rows.append(row))
            row = None
        elif t.type == "inline" and row is not None:
            row.append("".join(r[0] for r in _runs(t)).strip())
        i += 1
    b = Block(bid, "table", extra={"header": header})
    for k, cells in enumerate(rows):
        parts = []
        for h, c in zip(header or [""] * len(cells), cells):
            c_sp = " ".join(w for w in (_speak_chunk(x, False) for x in c.split()) if w)
            h_sp = " ".join(w for w in (_speak_chunk(x, False) for x in h.split()) if w)
            if c_sp:
                parts.append(f"{h_sp}: {c_sp}" if h_sp else c_sp)
        spoken = ", ".join(parts)
        if spoken and spoken[-1] not in ".!?":
            spoken += "."
        b.lines.append(Line(f"{bid}.{k}", spoken, tokens=[], cells=cells))
    return i, b


# ---- inline runs, sentences, speech text --------------------------------------
Run = tuple[str, int, str | None]  # (text, flags, href)


def _runs(inline) -> list[Run]:
    runs: list[Run] = []
    flags = 0
    href: str | None = None
    for c in inline.children or []:
        ct = c.type
        if ct == "text":
            runs.append((c.content, flags, href))
        elif ct == "code_inline":
            runs.append((c.content, flags | CODE, href))
        elif ct in ("softbreak", "hardbreak"):
            runs.append((" ", flags, href))
        elif ct == "strong_open":
            flags |= BOLD
        elif ct == "strong_close":
            flags &= ~BOLD
        elif ct == "em_open":
            flags |= EM
        elif ct == "em_close":
            flags &= ~EM
        elif ct == "s_open":
            flags |= STRIKE
        elif ct == "s_close":
            flags &= ~STRIKE
        elif ct == "link_open":
            flags |= LINK
            href = c.attrGet("href")
        elif ct == "link_close":
            flags &= ~LINK
            href = None
        elif ct == "image":
            alt = c.content or "image"
            runs.append((alt, flags, href))
        elif ct == "html_inline":
            runs.append((c.content, flags | CODE, href))
    return [r for r in runs if r[0]]


_ABBREV = {"e.g.", "i.e.", "etc.", "vs.", "mr.", "mrs.", "dr.", "st.", "no.", "approx.", "cf."}
_END_RE = re.compile(r"[.!?…]+[\"')\]]*")


def _sentences(runs: list[Run]) -> list[list[Run]]:
    """Split runs into sentences; never splits inside inline code."""
    text = "".join(r[0] for r in runs)
    code_mask = []
    for r in runs:
        code_mask += [bool(r[1] & CODE)] * len(r[0])
    cuts = []
    for m in _END_RE.finditer(text):
        end = m.end()
        if code_mask[m.start()]:
            continue
        if end < len(text) and not text[end].isspace():
            continue
        k = end
        while k < len(text) and text[k].isspace():
            k += 1
        if k >= len(text):
            continue
        word_start = text.rfind(" ", 0, m.start()) + 1
        if text[word_start:end].lower() in _ABBREV:
            continue
        nxt = text[k]
        if nxt.islower():
            continue
        cuts.append(k)
    if not cuts:
        return [runs]
    out: list[list[Run]] = []
    bounds = [0, *cuts, len(text)]
    for a, b in zip(bounds, bounds[1:]):
        out.append(_slice_runs(runs, a, b))
    return out


def _slice_runs(runs: list[Run], a: int, b: int) -> list[Run]:
    out: list[Run] = []
    pos = 0
    for text, fl, href in runs:
        s, e = pos, pos + len(text)
        pos = e
        lo, hi = max(a, s), min(b, e)
        if lo < hi:
            out.append((text[lo - s:hi - s], fl, href))
    return out


_URL_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|www\.)", re.I)
_DASHES = set("-–—")


def _keep_char(ch: str, in_code: bool) -> bool:
    if in_code:
        return unicodedata.category(ch)[0] in "LNPS" and not _is_pictograph(ch)
    cat = unicodedata.category(ch)
    if _is_pictograph(ch):
        return False
    if cat[0] in "LN" or cat[0] == "P":
        return True
    if cat in ("Sc", "Sm") and not (0x2190 <= ord(ch) <= 0x21FF):
        return True
    return False


def _is_pictograph(ch: str) -> bool:
    o = ord(ch)
    return (
        0x1F000 <= o <= 0x1FAFF
        or 0x2600 <= o <= 0x27BF
        or 0x2B00 <= o <= 0x2BFF
        or 0x2190 <= o <= 0x21FF
        or 0x2300 <= o <= 0x23FF
        or 0x25A0 <= o <= 0x25FF
        or o in (0x200D, 0xFE0E, 0xFE0F, 0x20E3)
    )


def _speak_chunk(chunk: str, in_code: bool) -> str:
    """The spoken form of one whitespace-free chunk ('' if nothing to say)."""
    if not in_code and _URL_RE.match(chunk):
        return ""
    return "".join(ch for ch in chunk if _keep_char(ch, in_code))


def _line(lid: str, runs: list[Run]) -> Line:
    """Build display tokens + spoken text where words are whitespace-separated."""
    tokens: list[list[Any]] = []
    words: list[str] = []
    # split every run into whitespace / non-whitespace pieces, then group
    # adjacent non-whitespace pieces (across runs) into one chunk = one word.
    pieces: list[tuple[str, int, str | None, bool]] = []  # text, flags, href, is_space
    for text, fl, href in runs:
        for m in re.finditer(r"\s+|\S+", text):
            pieces.append((m.group(), fl, href, m.group().isspace()))
    # trim leading/trailing whitespace
    while pieces and pieces[0][3]:
        pieces.pop(0)
    while pieces and pieces[-1][3]:
        pieces.pop()

    k = 0
    while k < len(pieces):
        text, fl, href, sp = pieces[k]
        if sp:
            tokens.append([" ", -1, 0, None])
            k += 1
            continue
        group = []
        while k < len(pieces) and not pieces[k][3]:
            group.append(pieces[k])
            k += 1
        spoken = "".join(_speak_chunk(t, bool(f & CODE)) for t, f, _, _ in group)
        has_word = any(c.isalnum() for c in spoken)
        if has_word:
            words.append(spoken)
            w = len(words) - 1
        else:
            w = -1
            punct = "".join(c for c in spoken if c in ".,;:!?")
            if any(c in _DASHES for c in spoken):
                punct = punct or ","
            if words and punct and words[-1][-1] not in ".,;:!?":
                words[-1] += punct[0]
        for t, f, h, _ in group:
            tokens.append([t, w, f, h])
    return Line(lid, " ".join(words), tokens=tokens if words else [])


# ---- Transcripts on disk -------------------------------------------------------------------
class TranscriptFile:
    """One Transcript file read as Claude Code appends to it."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._restart()

    def _restart(self) -> None:
        self.doc = Document()
        self._offset = 0
        # a character split across two reads is joined, not replaced
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def poll(self) -> list[Block]:
        """Read what was appended since the last poll; returns the new or changed Blocks."""
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if size < self._offset:  # file replaced: start over
            self._restart()
        if size == self._offset:
            return []
        with self.path.open("rb") as f:
            f.seek(self._offset)
            data = f.read(size - self._offset)
        self._offset += len(data)
        return self.doc.feed(self._decoder.decode(data))


def _subagent_dir(session_transcript: Path, session_id: str) -> Path:
    return Path(session_transcript).parent / session_id / "subagents"


def subagent_runs(session_transcript: Path, session_id: str) -> list[dict]:
    """The Session's Subagent runs, oldest first, as ``{agentId, agentType, description, status, toolUseId}``."""
    d = _subagent_dir(session_transcript, session_id)
    if not d.is_dir():
        return []
    out = []
    for meta in sorted(d.glob("agent-*.meta.json"), key=lambda p: p.stat().st_mtime):
        try:
            m = json.loads(meta.read_text())
        except (OSError, ValueError):
            m = {}
        out.append({
            "agentId": meta.name[len("agent-"):-len(".meta.json")],
            "agentType": m.get("agentType") or "agent",
            "description": m.get("description") or "",
            "status": "done" if m.get("finished") else "running",
            "toolUseId": m.get("toolUseId"),
        })
    return out


def subagent_transcript(session_transcript: Path, session_id: str, agent_id: str) -> Path | None:
    """The Transcript of one Subagent run, or None if there is no such run."""
    if not agent_id or "/" in agent_id or agent_id.startswith("."):
        return None
    p = _subagent_dir(session_transcript, session_id) / f"agent-{agent_id}.jsonl"
    return p if p.is_file() else None
