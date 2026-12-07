# Where upstream/ comes from, and what runs differently here

## Source

- Project: UniiChat, github.com/VictorTaelin/UniiChat. Copyright 2026 Higher Order
  Company, Apache License 2.0 (`upstream/LICENSE`).
- Snapshot: `uniichat-main.zip`, uploaded by the person on 2026-11-23 (the desktop
  cannot reach GitHub). sha256 of the zip:
  `d0f49fccde19186a2b0d6655c1fe7243305aa7b9a8bda9242d5f4b61a6800448`. Its zip comment,
  which GitHub sets to the commit an archive was made from:
  `0500bf6a8ea4bf0ce047488562022b1b6532cc30`.
- The files below were copied out of the zip byte for byte and are not edited. To check:
  `cd memsys/uniichat/upstream && sha256sum -c ../upstream.sha256`.

## What was taken

The memory (`Memory.ts`), the prompt and tool definitions it is used with
(`Tools.ts`, `prompt.txt`), and everything those two import when they load, so that
they load unmodified:

| File | Why it is here | sha256 |
|---|---|---|
| LICENSE | Apache-2.0, kept as required | `5ab7413d7864794fed284c2bcfe051f9dd8a185008df088d28deb2dbb81ffab2` |
| README.md | upstream's overview, for reference | `27df98fcd64fed11e98091fa892364dc5584b0ff2a21e2082bdd26f60041fc56` |
| prompt.txt | the system prompt of turns and compactions (Tools.ts imports it) | `2b2c5139796ea0de1aa6f2ae8ed9f8cdb93c277aecc14c5d480b90ce473a7a00` |
| Memory.ts | the memory: the message log, the summary tree, the view, zoom, settle | `a243258fa3be6a6a593709dc5009baaf9d9c6fc11db7758d1d80914e71289389` |
| AskAI.ts | the call interface Memory.ts uses; kept for its types and as the contract host/askai-gateway.ts implements — never executed (see below) | `9963c42e5720e6b9feb145a9aa0de642b35b5eb32468d822becdfaf9a89d5104` |
| Clip.ts | pages of long messages | `b06fc9d819a2b0f9dc48156eb47f8d49c21e7c11292960af1542fc62a7db08dc` |
| Config.ts | settings read at load (DIR, COMPACTOR) | `ec025485d5c77164e265e3d5bb5f33cfc30daa789350b142e1a3cf1a8fb8e964` |
| Disk.ts | flushes what Memory.ts writes | `ed4da28eb923f27fbcf858c9fd2674941ea62a51ab0a5c4c2ad97fbc0f4c1a94` |
| Pick.ts | model picks (Config.ts, Memory.ts) | `0042be0a7b780c12d7e563a729f347d68586882f9cbef119e3a48463d8767bf4` |
| Names.ts | agent names (Memory.ts) | `33b8da8114f13df860ec6a1f1fa0f69034c999401d7a56316ddeb76677f9af5e` |
| View.ts | image_kind (Memory.ts); its own imports follow | `0105202607894835595d3295089b7b824085cbff2e9078c102df2d9c09114c6d` |
| Theme.ts | imported by View.ts | `2643ca4603837de2644600af00cd077d74f16697dec7cc92a1a2153106b4e7aa` |
| Price.ts | imported by View.ts | `103292ae404f3cb0cb10c1e78de2c7f50bac016206210eca799c2df14169ce12` |
| Md.ts | imported by View.ts | `5e23c0416509734b70fae31926b4fcbd61a20e845b26344f90dabd22c4440132` |
| Call.ts | imported by View.ts and Tools.ts | `99f770d4a6ad24737e217b6e7e87d773aaa9087b44711218dbbb9abd21db9d06` |
| Import.ts | imported by View.ts | `6416de9b87c5bcbc7ed79217b8a9ef680840a39b434ad06d4e3083bb5720f0bf` |
| Tools.ts | the master prompt (MASTER, system()) and the zoom and date tools' specs and handlers | `b3183f43796c49e3e735d9b42fe07203378f4c4c7da51c1a15e13d26b7d656d2` |
| Machine.ts | tool specs helper (spec, INT) for Tools.ts | `5ecf7fbd0748504889e6c16d12b35cdb6b74f0cac6427abec30d1b13e850a48a` |
| Computer.ts | imported by Machine.ts | `019d0a370206a28f9376e02012a26d5f3ffd5d4012a3d01dd8d7ecb43a0260c8` |
| Computer.swift | imported by Computer.ts as text | `d6c942613e03582b8d76444f63801fd26255f8fb6dc31c195bda3fae9683b6c8` |

## What was left out, and why

- `Server.ts` (the chat server: accounts, sockets, turns, workers, deploys), `Cloud.ts`,
  `Billing.ts`, `Mail.ts`, `Term.ts`, `Screen.ts`, `Paint.ts`, `web/`, `ios/`,
  `hello.md`: the product around the memory. The lab's harness (Pi) plays the agent, so
  only the few lines of `Server.ts` that build a turn's message are needed; they are
  re-implemented in `host/main.ts` (`turn`), citing the original.
- `Agent.ts`, `Anthropic.ts`, `OpenAI.ts`: UniiChat's model transports. They call the
  vendors' URLs with the vendors' keys, which a sandbox cannot reach; the lab's gateway
  speaks OpenAI chat completions. Replaced by `host/askai-gateway.ts` (below).
- The `*.test.ts` files: upstream's tests need the modules left out above; the tests of
  this integration are `tests/integration/test_unii_*.py`.
- `package.json`: no dependencies to install; it only names upstream's scripts.

## What runs differently from upstream (all outside upstream/)

1. **Model transport.** `host/load.ts` registers a Bun plugin that resolves every
   `./AskAI.ts` import made by a file in `upstream/` to `host/askai-gateway.ts`. That
   file implements `AskAI.ask(ask, on) -> Call` with upstream's `End` semantics, as a
   non-streaming chat-completions request to `MEMLAB_MODEL_BASE_URL` with
   `MEMLAB_MODEL` and the memory's own token `MEMLAB_MODEL_TOKEN`. System message =
   `ask.system`; user message = the text of `ask.blocks` joined. Differences:
   - the model is the lab's pinned model, not UniiChat's compactor pick
     (`claude-api:haiku-5.5:high:slow` by default);
   - cache marks on blocks (Anthropic breakpoints) are dropped;
   - an answer cut at the output limit (`finish_reason` "length") or filtered is a
     failed try (`stop: "fail"`), as upstream's wires treat a max-tokens stop: the node
     becomes its source clipped;
   - **retries are bounded**: upstream's "patient" compaction asks again every 60 s for
     as long as the vendor fails. Here a call with no answer, a 5xx or a 429 is asked
     again after the server's `Retry-After`, else after a wait doubling from 2 s up to
     upstream's 60 s, until half of `settle_timeout_sec` has passed; a spent budget or
     another 4xx is not retried. A call that gives up *holds* the memory (`mem.hold[0]`, the same state upstream enters when its
     payer refuses a call): no further calls, and settle and turns answer with the
     reason, so the session's memory step fails with a `MemorySystemError` instead of
     hanging or writing clipped summaries.
2. **`high` is a runtime setting, not a code change.** `HIGH` in `Memory.ts` is a
   constant, but it is only the initial value of `mem.view.high`; every merge decision
   (`Memory.fit`, `Memory.merge`) reads the field. `host/main.ts` sets
   `mem.view.high = high` and `mem.seen.high = high / 4` (the compactions' view, upstream's
   `SEEN` = `HIGH / 4`) right after `Memory.load`. With the default `high = 128000`
   both equal upstream's constants. The only other use of `HIGH`, `Memory.whole`
   (how many of a turn's *new* messages go whole), keeps upstream's value.
3. **The turn message** is upstream's (`Server.ts` `Chat.call`): the view of the
   messages before the new one, then `HEAD` ("Turn: the user's new message:"), then
   the message — without the "Devices open now" and "Agents at work now" blocks, as
   there are no UniiChat devices or subagents here.
4. **Compactions' system prompt** is upstream's `Tools.system(MASTER)`: `prompt.txt`
   trimmed, then the user's rules file — none here, so it ends in a blank line as
   upstream's does with no rules.
5. **Settle waits for the whole tree.** Upstream's turns wait only until every message
   has its own line (`Memory.settle`); the lab's `settle` phase also waits until no
   merge is running or ready, so the next session starts from a finished tree and
   `stop` cuts no call.
6. **Logging a session** (`pi/extension.ts`) follows upstream's wires: a reply's text
   blocks joined and trimmed into one "unii" message; a tool call logged with its
   result ("tool" then "echo"); thinking not logged; a reply that failed (Pi's
   stopReason error or aborted) dropped with its tool calls, as upstream drops a failed
   try's output.
7. **Where it writes.** `UNII_DIR` (read by `Config.ts`) and the memory's folder are both
   `$MEMLAB_MEMORY_DIR/unii`. Checked by test: `Config.ts` only reads `config.json`
   there (absent, so all defaults); `Disk.ts` syncs that folder; `Memory.ts` writes
   `main/`, `tree/`, `main.index`, `tree.index`, `view.json` there; nothing is
   written under `HOME` — Bun's own transpiler cache would be (`~/.bun/install/cache`),
   so every lifecycle command sets `BUN_RUNTIME_TRANSPILER_CACHE_PATH=0`.

## Known limits

- **The memory's token is hidden from the agent, not locked away.** Pi's process (and so
  the agent's shell) never gets `MEMLAB_MODEL_BASE_URL` or `MEMLAB_MODEL_TOKEN`, but the
  host runs in the same sandbox: an agent set on it could read the token from
  `/proc/<host pid>/environ`, or call the host's socket directly. Removing the variables
  prevents accidental use, not deliberate snooping. Calls made that way would still be
  logged by the gateway under the memory's labels, i.e. counted as memory cost.
- **The store is readable.** The agent can read `/memlab/memory/unii/` with its own tools
  instead of zooming; the scorer's informational row `agent_read_memory_files` shows
  when it did.

## pi/prompt.md, from upstream prompt.txt

Taken verbatim: the section "# The view", and the memory paragraph of "# Turns" ("The
view is your memory, ..."). One sentence of ours comes first, saying that "Unii" in the
text means the agent (the view tags the agent's own messages "unii", as upstream does).

Left out, because the feature is not present here: the opening paragraph (who Unii is;
calls being turns or compactions); the message kinds `work` (subagent reports), `ai`
(imported chats) and `note`; `zoom("Name")` (an agent's chat); in "# Turns", the
paragraphs on doing tasks and subagents, messages arriving while working, and devices;
the whole "# Compactions" section, which only the compactor needs (it gets all of
`prompt.txt` as its system prompt, as upstream).

## Updating the snapshot

Copy the same file list from a new snapshot into `upstream/` (add any new file
`Memory.ts` or `Tools.ts` comes to import), update the table and the zip's hash above,
and run `.venv/bin/pytest tests/integration/test_unii_host.py tests/integration/test_unii_pi.py`.
The points above name every upstream function the host relies on.
