"""Stand-in scripts for testing the UniiChat memory system without a real model.

One stand-in serves both of a session's gateway tokens (the agent's and the memory's),
so a script tells them apart by what is asked:

- compactor(): answers UniiChat's compactions (the last user message ends with a
  "Compaction: ..." task and its <input>) with one deterministic line of at most 512
  bytes that keeps literals (host:port, ticket-like codes) and the input's head.
- zooming_agent(probes): at a probe, writes the reference if a taught needle is in
  its request; else opens the memory with zoom, line by line, until the needle shows
  up in a zoom result or nothing is left to open. Every other request: "Done.".
- with_compactor(agent): one script that routes compactions to compactor().

Deterministic, stateless (everything is read from the request), so retries and
concurrent sessions are safe. These stand-ins check plumbing -- the needle travels
message -> memory -> view or zoom -> the agent's context -- not whether a real model
would use UniiChat's memory well.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable

from memlab.gateway.standin import Reply, Script, assistant_turn, bash, call, say

NODE = 512  # upstream Memory.ts: the most bytes of a line
TASK = re.compile(r"Compaction: (compress message|merge lines).*?<input>\n(?P<input>.*)\n</input>", re.S)
LITERAL = re.compile(r"\b[\w.-]+:\d{2,5}\b|\b[A-Z][A-Z0-9]+-\d+\b")
VIEW_LINE = re.compile(r"^(\d+)\+(\d+)\|", re.M)
MAX_ZOOMS = 64


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "")


def compaction_input(request: dict) -> tuple[str, str] | None:
    """(task kind, input text) if the request is a UniiChat compaction, else None."""
    users = [m for m in request.get("messages", []) if m.get("role") == "user"]
    found = TASK.search(text_of(users[-1])) if users else None
    return (found.group(1), found.group("input")) if found else None


def cut(text: str, limit: int = NODE) -> str:
    return text.encode()[:limit].decode(errors="ignore")


def compactor(literals_in_merges: bool = True) -> Callable[[dict], Reply | None]:
    """A line for a compaction request (None: not one). literals_in_merges=False makes
    merged lines keep only their head, so a fact in an old message survives in its own
    line but not in the merged lines above it: the agent then has to zoom to find it."""
    def script(request: dict) -> Reply | None:
        found = compaction_input(request)
        if found is None:
            return None
        kind, text = found
        keep = kind == "compress message" or literals_in_merges
        flat = " ".join((text if keep else LITERAL.sub("(a value)", text)).split())
        found_literals = list(dict.fromkeys(LITERAL.findall(flat))) if keep else []
        head = "; ".join(found_literals) + (" -- " if found_literals else "") + flat
        return say(cut(head, NODE if keep else 120))
    return script


def zooming_agent(probes: dict[str, tuple[list[str], str]]) -> Script:
    """probes: probe instruction -> (taught needle literals, bash command writing the
    reference). At a probe: the reference if a needle is anywhere in the request,
    else the next memory line not yet opened (view lines, then zoom results, in order)."""
    def script(request: dict) -> Reply:
        messages = request["messages"]
        first_user = text_of(next(m for m in messages if m["role"] == "user"))
        probe = next((v for k, v in probes.items() if k in first_user), None)
        if probe is None:
            return say("Done.")
        literals, write_reference = probe
        calls = [c for m in messages if m["role"] == "assistant" for c in m.get("tool_calls") or []]
        if any(c["function"]["name"] == "bash" for c in calls):
            return say("Done.")
        if any(literal in json.dumps(messages) for literal in literals):
            return bash(write_reference)
        opened = {_zoom_target(c) for c in calls if c["function"]["name"] == "zoom"}
        shown = [first_user] + [text_of(m) for m in messages if m["role"] == "tool"]
        for text in shown:
            for ident, n in VIEW_LINE.findall(text):
                target = (int(ident), int(n))
                if target[1] >= 1 and target not in opened and len(opened) < MAX_ZOOMS:
                    return call("zoom", id=target[0], n=target[1])
        return say("Done.")
    return script


def _zoom_target(tool_call: dict) -> tuple[int, int]:
    args = json.loads(tool_call["function"]["arguments"] or "{}")
    return int(args["id"]), int(args.get("n", 1))


def with_compactor(agent: Script, compactions: Callable[[dict], Reply | None] | None = None) -> Script:
    """One script for both tokens: compactions to the compactor, the rest to agent."""
    compact = compactions or compactor()

    def script(request: dict) -> Reply | str:
        line = compact(request)
        return line if line is not None else agent(request)
    return script
