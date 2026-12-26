"""Builders for hand-written Transcript entries matching Claude Code's format.

No real Transcript content is used anywhere in the tests.
"""

from __future__ import annotations

import itertools
import json

_n = itertools.count()


def _uuid() -> str:
    return f"u-{next(_n):04d}"


def user(text: str, **kw) -> dict:
    return {"type": "user", "uuid": _uuid(), "message": {"role": "user", "content": text}, **kw}


def assistant_text(text: str) -> dict:
    return {"type": "assistant", "uuid": _uuid(),
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def thinking(text: str) -> dict:
    return {"type": "assistant", "uuid": _uuid(),
            "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": text, "signature": "x"}]}}


def tool_use(name: str, tool_id: str, **inp) -> dict:
    return {"type": "assistant", "uuid": _uuid(),
            "message": {"role": "assistant",
                        "content": [{"type": "tool_use", "id": tool_id, "name": name, "input": inp}]}}


def tool_result(tool_id: str, text: str, tool_use_result=None) -> dict:
    e = {"type": "user", "uuid": _uuid(),
         "message": {"role": "user",
                     "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": text}]}}
    if tool_use_result is not None:
        e["toolUseResult"] = tool_use_result
    return e


def noise() -> list[dict]:
    """Entry types the reader must ignore."""
    return [
        {"type": "mode", "mode": "x"},
        {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "hidden"}},
        {"type": "system", "content": "hidden"},
        {"type": "api-request-blob", "message": {"role": "user", "content": [{"type": "text", "text": "hidden"}]}},
        {"type": "queue-operation", "content": "hidden"},
    ]


def jsonl(*entries) -> str:
    flat = []
    for e in entries:
        flat.extend(e if isinstance(e, list) else [e])
    return "".join(json.dumps(e) + "\n" for e in flat)
