"""Seam 2: the Transcript reader, tested through Document.feed()."""

from cc_reader.transcript import Document

from transcripts import (assistant_text, jsonl, noise, thinking, tool_result,
                         tool_use, user)


def feed(*entries):
    d = Document()
    d.feed(jsonl(*entries))
    return [b.to_json() for b in d.blocks]


def spoken(blocks):
    return [ln["spoken"] for b in blocks for ln in b["lines"]]


def words_of(line):
    """Display text grouped by word index."""
    out = {}
    for text, w, *_ in line["tokens"]:
        if w >= 0:
            out[w] = out.get(w, "") + text
    return [out[k] for k in sorted(out)]


# ---- which entries are kept ----------------------------------------------------

def test_only_claude_text_prompts_and_tools_are_kept():
    blocks = feed(noise(), user("Fix the bug"), thinking("secret thoughts"),
                  assistant_text("Done."))
    assert [b["kind"] for b in blocks] == ["prompt", "prose"]
    assert blocks[0]["text"] == "Fix the bug"
    assert "secret" not in str(blocks)


def test_meta_and_system_injected_user_entries_are_skipped():
    blocks = feed(user("injected", isMeta=True), user("<system-reminder>x</system-reminder>"),
                  user("<task-notification>x</task-notification>"))
    assert blocks == []


def test_slash_command_prompt_shows_command():
    blocks = feed(user("<command-message>x</command-message><command-name>/review</command-name>"
                       "<command-args>main</command-args>"))
    assert blocks[0]["text"] == "/review main"


def test_prompt_is_not_readable():
    assert feed(user("hello"))[0]["readable"] is False


# ---- sentences ------------------------------------------------------------------

def test_paragraph_splits_into_sentence_lines():
    b = feed(assistant_text("First one. Second one! Third? Yes."))
    assert spoken(b) == ["First one.", "Second one!", "Third?", "Yes."]


def test_no_split_on_abbreviations_decimals_or_lowercase_followers():
    b = feed(assistant_text("Use e.g. Python 3.12 here. version 2. then more. Next part."))
    assert spoken(b) == ["Use e.g. Python 3.12 here. version 2. then more.", "Next part."]


def test_no_split_inside_inline_code():
    b = feed(assistant_text("Run `a. B` now. Then stop."))
    assert spoken(b) == ["Run a. B now.", "Then stop."]


def test_headings_and_list_items_are_single_lines():
    b = feed(assistant_text("## Setup Steps\n\n- First thing. Second sentence.\n- Other\n\n1. one\n2. two"))
    kinds = [(x["kind"], x.get("marker")) for x in b]
    assert kinds == [("heading", None), ("item", "•"), ("item", "•"), ("item", "1."), ("item", "2.")]
    assert spoken(b)[1] == "First thing. Second sentence."


def test_nested_list_depth():
    b = feed(assistant_text("- a\n  - b"))
    assert [x["depth"] for x in b] == [1, 2]


# ---- speech text rules ---------------------------------------------------------

def test_inline_code_is_spoken_as_written():
    b = feed(assistant_text("Open `app.py` and run `npm test` now."))
    assert spoken(b) == ["Open app.py and run npm test now."]


def test_link_text_spoken_url_never():
    b = feed(assistant_text("See [the docs](https://example.com/very/long) or https://example.org/x today."))
    assert spoken(b) == ["See the docs or today."]
    line = b[0]["lines"][0]
    assert any(t[3] == "https://example.com/very/long" for t in line["tokens"])


def test_emoji_and_symbols_are_skipped():
    b = feed(assistant_text("✅ Tests pass 🎉 → ship it ★ now."))
    assert spoken(b) == ["Tests pass ship it now."]


def test_dash_becomes_pause():
    b = feed(assistant_text("Fast — and free."))
    assert spoken(b) == ["Fast, and free."]


def test_formatting_does_not_split_words():
    b = feed(assistant_text("This is **very** important, *really*."))
    line = b[0]["lines"][0]
    assert line["spoken"] == "This is very important, really."
    assert words_of(line) == ["This", "is", "very", "important,", "really."]


def test_every_spoken_word_has_display_tokens():
    b = feed(assistant_text("Hello 🎉 **big** `x.y` [link](http://a) world."))
    line = b[0]["lines"][0]
    assert len(words_of(line)) == len(line["spoken"].split())


def test_symbol_only_paragraph_has_no_lines():
    assert feed(assistant_text("🎉🎉")) == []


# ---- non-readable blocks -------------------------------------------------------

def test_code_blocks_are_shown_not_readable():
    b = feed(assistant_text("Run this:\n\n```bash\nnpm test\n```\n\nDone."))
    assert [(x["kind"], x["readable"]) for x in b] == [("prose", True), ("code", False), ("prose", True)]
    assert b[1]["lang"] == "bash" and b[1]["text"] == "npm test"
    assert b[1]["lines"] == []


def test_table_rows_spoken_as_column_value_pairs():
    b = feed(assistant_text("| Name | Size |\n|---|---|\n| `app.py` | 2 KB |\n| ✅ ok | 3 |"))
    t = b[0]
    assert t["kind"] == "table" and t["readable"] is False
    assert t["header"] == ["Name", "Size"]
    assert [ln["spoken"] for ln in t["lines"]] == ["Name: app.py, Size: 2 KB.", "Name: ok, Size: 3."]
    assert t["lines"][0]["cells"] == ["app.py", "2 KB"]


# ---- tools and subagents -------------------------------------------------------

def test_tool_call_label_with_result_update():
    d = Document()
    first = d.feed(jsonl(tool_use("Bash", "t1", command="npm test", description="Run tests")))
    assert first[0].to_json()["summary"] == "Ran: Run tests"
    assert first[0].to_json()["result"] is None
    changed = d.feed(jsonl(tool_result("t1", "3 passed")))
    assert [b.id for b in changed] == [first[0].id]
    assert changed[0].to_json()["result"] == "3 passed"
    assert len(d.blocks) == 1


def test_subagent_reference_gets_agent_id_and_status():
    d = Document()
    d.feed(jsonl(tool_use("Agent", "t9", description="Find auth code", subagent_type="Explore", prompt="...")))
    b = d.blocks[0].to_json()
    assert (b["kind"], b["agentType"], b["status"]) == ("subagent", "Explore", "running")
    d.feed(jsonl(tool_result("t9", "report", {"agentId": "abc", "status": "completed"})))
    b = d.blocks[0].to_json()
    assert (b["agentId"], b["status"]) == ("abc", "done")


def test_async_subagent_launch_stays_running():
    d = Document()
    d.feed(jsonl(tool_use("Agent", "t9", description="x"),
                 tool_result("t9", "launched", {"agentId": "abc", "status": "async_launched"})))
    assert d.blocks[0].to_json()["status"] == "running"


def test_subagent_handback_is_readable_prose():
    b = feed(tool_use("SubagentHandback", "h1", message="## Findings\n\nAll good."))
    assert [(x["kind"], x["readable"]) for x in b] == [("heading", True), ("prose", True)]
    assert spoken(b) == ["Findings", "All good."]


# ---- incremental reading ---------------------------------------------------------

def test_partial_lines_wait_for_the_rest():
    text = jsonl(assistant_text("One."), assistant_text("Two."))
    cut = len(text) - 10
    d = Document()
    assert [b.lines[0].spoken for b in d.feed(text[:cut])] == ["One."]
    assert [b.lines[0].spoken for b in d.feed(text[cut:])] == ["Two."]
    assert len(d.blocks) == 2


def test_feed_returns_only_new_blocks():
    d = Document()
    d.feed(jsonl(assistant_text("One.")))
    new = d.feed(jsonl(assistant_text("Two.")))
    assert [b.lines[0].spoken for b in new] == ["Two."]


def test_ids_are_stable_across_readers():
    text = jsonl(user("hi"), assistant_text("A. B."))
    assert [b.id for b in Document().blocks] == []
    d1, d2 = Document(), Document()
    d1.feed(text)
    d2.feed(text)
    assert [ln.id for b in d1.blocks for ln in b.lines] == [ln.id for b in d2.blocks for ln in b.lines]


def test_garbage_lines_are_ignored():
    d = Document()
    d.feed("not json\n[1,2]\n" + jsonl(assistant_text("Fine.")))
    assert len(d.blocks) == 1


# ---- Transcripts on disk ---------------------------------------------------------------------

def test_transcript_file_joins_a_character_split_across_two_reads(tmp_path):
    from cc_reader.transcript import TranscriptFile
    raw = jsonl(user("x"), assistant_text("Café crème.")).replace("\\u00e9", "é").replace("\\u00e8", "è").encode()
    cut = raw.index("é".encode()) + 1  # in the middle of the two bytes of é
    path = tmp_path / "t.jsonl"
    path.write_bytes(raw[:cut])
    t = TranscriptFile(path)
    t.poll()
    with path.open("ab") as f:
        f.write(raw[cut:])
    t.poll()
    assert [ln.spoken for b in t.doc.blocks for ln in b.lines] == ["Café crème."]


def test_transcript_file_starts_over_when_the_file_is_replaced(tmp_path):
    from cc_reader.transcript import TranscriptFile
    path = tmp_path / "t.jsonl"
    path.write_text(jsonl(user("x"), assistant_text("A first long line of text.")))
    t = TranscriptFile(path)
    t.poll()
    path.write_text(jsonl(assistant_text("New.")))
    t.poll()
    assert [ln.spoken for b in t.doc.blocks for ln in b.lines] == ["New."]
