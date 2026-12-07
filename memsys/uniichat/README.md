# uniichat — UniiChat's memory as a lab memory system

UniiChat (github.com/VictorTaelin/UniiChat) keeps one chat forever. Every message is
logged; each gets a one-line summary (at most 512 bytes; a short message is its own
line), and neighbouring lines are merged in pairs, again and again, into a binary tree.
Each turn the agent is shown a *view* of the whole chat — recent messages one line each,
older ones covered by fewer, broader lines once the view passes `high` bytes — and it
can open any line into the two it was made from with the `zoom` tool, down to the
original message. Summaries are written in the background by a model (the
"compactor").

Here each Pi session is one UniiChat turn, and the memory is UniiChat's own code,
vendored unmodified in `upstream/` (what was taken, and every difference:
PROVENANCE.md).

## The parts

| Path | What it is |
|---|---|
| `memsys.toml` | the manifest (docs/contracts.md §6): needs Bun, calls the model, params `high` and `settle_timeout_sec` |
| `upstream/` | UniiChat's files, byte for byte (`upstream.sha256`) |
| `host/main.ts` | the host: one Bun process per session that loads the memory from `$MEMLAB_MEMORY_DIR/unii` and serves it on a Unix socket; also the lifecycle commands |
| `host/load.ts` | loads `upstream/Memory.ts` and `upstream/Tools.ts` with their `./AskAI.ts` import redirected to … |
| `host/askai-gateway.ts` | … UniiChat's model-call interface, implemented over the lab's gateway (OpenAI chat completions, the memory's own token) |
| `pi/extension.ts` | the Pi binding: rewrites the session's first message into UniiChat's turn text, logs the session into the memory, registers `zoom` and `date` |
| `pi/prompt.md` | appended to Pi's system prompt: UniiChat's own explanation of the view and zoom |
| `testing/` | stand-ins (compactor, a zooming agent) and a runner for tests |

## One session

    start   bun host/main.ts --start     host up, memory loaded, socket answering
    pi      pi -e pi/extension.ts --append-system-prompt pi/prompt.md …
              first model call: /turn logs the instruction as a "user" message and
                returns  <chat> view lines </chat> + "Turn: the user's new message:" + instruction
              as the session goes: replies logged as "unii", each tool call with its
                result as "tool" + "echo"; summaries are written meanwhile
              zoom(id, n) / date(id): answered by upstream's handlers
    settle  bun host/main.ts --settle    every summary written; fails, with the reason, if
                                         the memory's model calls failed, a host call failed,
                                         or the session never asked for its turn (Pi only
                                         prints an extension's error and goes on without it)
    export  bun host/main.ts --export    /memlab/memory-export.txt: the view the next session
                                         will be shown, every message, every summary
    stop    bun host/main.ts --stop      flushed to disk; the host exits

Only `/memlab/memory/unii/` carries over between sessions (UniiChat's `main/` and
`tree/` logs, their indexes and `view.json`). The host's log goes to
`/logs/agent/memsys/uniichat-host.log`; its socket is `/tmp/memlab-uniichat.sock`
(`MEMLAB_UNII_LOG`, `MEMLAB_UNII_SOCKET` override them).

## Params

- `high` (default 128000, upstream's value): bytes of view past which the oldest lines
  are merged down to half. Lines are at most 512 bytes, so 128 KB is some 250 or more
  messages: in short scenarios the view shows every message's own line and nothing
  merges. A variant
  with a small `high` (e.g. 4000) exercises merging and zooming:

      conditions = ["none", "oracle", "uniichat", "uniichat-small"]
      [variants.uniichat-small]
      system = "uniichat"
      params = { high = 4000 }

- `settle_timeout_sec` (600): the longest a turn or the settle phase waits for summaries.

## Tests

    sh tools/install-bun.sh && sh tools/install-pi.sh      # once
    .venv/bin/pytest tests/unit/test_unii_vendor.py tests/integration/test_unii_host.py tests/integration/test_unii_pi.py
    .venv/bin/pytest tests/e2e/test_unii_batch.py    # ~1 min: the three scenarios through Harbor and the sandbox

The whole offline comparison (none, oracle, uniichat, uniichat-small; 2 attempts) with a
results table: `.venv/bin/python tools/run_uniichat_check.py [--home DIR]`. The same
batch for the laptop, with a real model and Docker: `configs/uniichat.toml`.

The model is the stand-in (`testing/unii_standins.py`), so the tests check plumbing:
messages reach the memory, summaries go through the gateway on the memory's token, the
view reaches the next session, merged lines appear with a small `high`, and an agent
that zooms finds what the view no longer shows. They say nothing about how well a real
model summarizes or uses zoom.
