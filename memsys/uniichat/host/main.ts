// The UniiChat memory host: one process per session that owns the memory (upstream
// Memory.ts, unmodified) and serves it to the harness over a Unix socket.
//
//   bun host/main.ts --start    start the host in the background, return once it answers
//   bun host/main.ts --serve    be the host (what --start runs)
//   bun host/main.ts --settle   wait till every summary is built (exit 1: why not)
//   bun host/main.ts --export   write the memory export (memory-export.txt beside the memory dir)
//   bun host/main.ts --stop     flush, stop the host, wait till it is gone
//
// The API (POST, JSON in and out), used by the harness bindings (pi/extension.ts):
//   /tools            the zoom and date tool specs, as upstream Tools.ts declares them
//   /turn   {text}    log the user's message; answer the text UniiChat puts in a turn's
//                     user message: the view before it, then HEAD, then the message
//   /push   {messages: [{kind, text}]}   log messages (kinds as upstream: unii, tool, echo...)
//   /tool   {name, args}                 run zoom or date with upstream's own handler
//   /settle, /export, /stop, /ping
//
// Environment (memsys contract, docs/contracts.md §6.4): MEMLAB_MEMORY_DIR (state goes
// in its unii/ folder, and nowhere else), MEMLAB_MEMSYS_PARAMS ({high,
// settle_timeout_sec}), MEMLAB_MODEL_BASE_URL / MEMLAB_MODEL / MEMLAB_MODEL_TOKEN (the
// compactor's calls, through host/askai-gateway.ts). MEMLAB_UNII_SOCKET and
// MEMLAB_UNII_LOG place the socket and the host's log (defaults below).

import * as fs from "node:fs";
import * as path from "node:path";

const MEMORY_DIR = process.env.MEMLAB_MEMORY_DIR ?? "/memlab/memory";
const STATE = path.join(MEMORY_DIR, "unii");
const EXPORT = path.join(path.dirname(MEMORY_DIR), "memory-export.txt");
const SOCKET = process.env.MEMLAB_UNII_SOCKET ?? "/tmp/memlab-uniichat.sock";
const LOG = process.env.MEMLAB_UNII_LOG ?? "/logs/agent/memsys/uniichat-host.log";
const PARAMS = { high: 128000, settle_timeout_sec: 600, ...JSON.parse(process.env.MEMLAB_MEMSYS_PARAMS || "{}") };

// a turn's head, as in upstream Server.ts (const HEAD, not exported)
const HEAD = "Turn: the user's new message:\n\n";

// the kinds a harness logs (upstream AskAI.ts Kind, less "mind": thoughts are never logged)
const KINDS = ["user", "work", "unii", "tool", "echo", "note"];

// the tools of upstream's that reach the memory (the rest need UniiChat's devices)
const MEMORY_TOOLS = ["zoom", "date"];

async function main(): Promise<number> {
  const cmd = process.argv[2];
  switch (cmd) {
    case "--serve":
      await serve();
      return -1;
    case "--start":
      return start();
    case "--settle":
    case "--export":
    case "--stop": {
      const out = await call(cmd.slice(2), {}).catch((err) => ({ error: "no memory host at " + SOCKET + ": " + err.message }));
      if (out.error) {
        console.error("uniichat " + cmd + ": " + out.error);
        return 1;
      }
      return cmd === "--stop" ? gone() : 0;
    }
  }
  console.error("usage: bun host/main.ts --start | --serve | --settle | --export | --stop");
  return 2;
}

// A client call over the socket: the answer's JSON; {error} on a failure the host reports.
async function call(what: string, body: object): Promise<any> {
  // timeout: false — a settle may take as long as settle_timeout_sec
  const res = await fetch("http://unii/" + what, { method: "POST", body: JSON.stringify(body), unix: SOCKET, timeout: false } as any);
  return res.json();
}

async function start(): Promise<number> {
  if (await call("ping", {}).then(() => true, () => false)) {
    console.error("uniichat --start: a host already answers at " + SOCKET);
    return 1;
  }
  fs.mkdirSync(path.dirname(LOG), { recursive: true });
  const log = fs.openSync(LOG, "a");
  // no transpiler cache under $HOME: it would be state outside the memory folder
  const env = { ...process.env, BUN_RUNTIME_TRANSPILER_CACHE_PATH: "0" };
  const child = Bun.spawn([process.execPath, import.meta.path, "--serve"], { stdin: "ignore", stdout: log, stderr: log, env });
  child.unref();
  for (const until = Date.now() + 30_000; Date.now() < until; await Bun.sleep(100)) {
    if (child.exitCode !== null) {
      console.error("uniichat --start: the host exited (" + child.exitCode + "); its log, " + LOG + ":\n" + tail(LOG));
      return 1;
    }
    if (await call("ping", {}).then(() => true, () => false)) {
      return 0;
    }
  }
  console.error("uniichat --start: no answer at " + SOCKET + " within 30 s; log " + LOG + ":\n" + tail(LOG));
  return 1;
}

// --stop returns once the host has let go of the socket
async function gone(): Promise<number> {
  for (const until = Date.now() + 10_000; Date.now() < until; await Bun.sleep(100)) {
    if (!fs.existsSync(SOCKET)) {
      return 0;
    }
  }
  console.error("uniichat --stop: the host did not exit within 10 s");
  return 1;
}

function tail(file: string): string {
  return fs.existsSync(file) ? fs.readFileSync(file, "utf8").slice(-2000) : "(no log)";
}

async function serve(): Promise<void> {
  // Config.ts reads UNII_DIR as it loads: its DIR holds nothing here but is what Disk.ts
  // syncs, so it is the state folder too. Nothing upstream writes outside it.
  process.env.UNII_DIR = STATE;
  fs.mkdirSync(STATE, { recursive: true });
  const { Memory, Tools, MASTER, Disk, onFatal } = await import("./load.ts");

  // what a compaction shares with the chat's turns (upstream Server.ts Chat.share): the
  // same system prompt; Memory.ask puts the compactor's pick over the rest
  const share = () => ({ system: Tools.system(MASTER), searches: 0, server: "" }) as any;
  const mem = Memory.load(STATE, share);
  // HIGH is only the first value of view.high; fit() and merge() read the field. The
  // compactions' view keeps upstream's ratio (SEEN = HIGH / 4).
  mem.view.high = PARAMS.high;
  mem.seen.high = Math.floor(PARAMS.high / 4);
  Memory.fit(mem);

  // a compaction that gave up holds the chat's side, as upstream holds it when its payer
  // refuses: no more calls; settle() and turns answer why
  onFatal((why) => {
    console.error("memory model calls failed: " + why);
    mem.hold[0] ??= "The memory's model calls failed: " + why;
    Memory.fit(mem);
  });

  const timeout = () => AbortSignal.timeout(PARAMS.settle_timeout_sec * 1000);

  // Pi reports an extension's error and goes on without it, so a session whose binding
  // failed would look like a session without memory. The host keeps what went wrong,
  // and whether the session asked for its turn at all, and settle fails on either.
  const problems: string[] = [];
  let turned = false;
  const tools = { mem, agents: new Map() } as any;

  // every summary built (not only the messages' own lines, which is all a turn waits
  // for), so the next session starts from a finished tree and no call is cut by --stop
  async function settle_all(): Promise<string | null> {
    const signal = timeout();
    const why = await Memory.settle(mem, mem.count, signal);
    if (why !== null) {
      return signal.aborted ? "settle timed out after " + PARAMS.settle_timeout_sec + " s" : why;
    }
    const idle = () => mem.busy.size === 0 && mem.ready[0].every((queue: number[]) => queue.length === 0);
    await new Promise<void>((resolve) => {
      const check = () => {
        if (idle() || mem.hold[0] !== null || signal.aborted) {
          mem.wait.delete(check);
          resolve();
        }
      };
      mem.wait.add(check);
      signal.addEventListener("abort", check);
      check();
    });
    return mem.hold[0] ?? (idle() ? null : "settle timed out after " + PARAMS.settle_timeout_sec + " s");
  }

  // the turn's user message as upstream Server.ts Chat.call builds it, less its
  // devices and agents-at-work blocks (no UniiChat devices or subagents here)
  async function turn(text: string): Promise<object> {
    const [first] = Memory.push(mem, [{ kind: "user", text }]);
    const from = Memory.whole(mem, first.i);
    const why = await Memory.settle(mem, from, timeout());
    if (why !== null) {
      problems.push("the turn could not be built: " + why);
      return { error: why };
    }
    turned = true;
    const view = Memory.view(mem, from).map((block: { text: string }) => block.text).join("");
    const said = Memory.say(mem, Math.max(first.i, from), mem.count).text;
    return { text: view + HEAD + said, id: first.i };
  }

  function write_export(): object {
    const view = Memory.view(mem).map((block: { text: string }) => block.text).join("");
    const messages = Array.from({ length: mem.count }, (_, i) => Memory.agent_line(Memory.message(mem, i)) + "\n");
    const summaries: string[] = [];
    for (const l of Memory.levels(mem)) {
      for (const [part, text] of Memory.level(mem, l)) {
        summaries.push(Memory.line(part, text) + "\n");
      }
    }
    const text =
      "=== uniichat: the view (what the next session is shown) ===\n" + view +
      "=== uniichat: messages (id|kind: text) ===\n" + messages.join("") +
      "=== uniichat: summaries (id+n|line) ===\n" + summaries.join("");
    fs.writeFileSync(EXPORT, text);
    return { path: EXPORT, bytes: Buffer.byteLength(text) };
  }

  const routes: Record<string, (body: any) => Promise<object> | object> = {
    ping: () => ({ count: mem.count }),
    tools: () => ({ tools: Tools.list(tools, "main").filter((t: { name: string }) => MEMORY_TOOLS.includes(t.name)) }),
    turn: (body) => turn(String(body.text)),
    push: (body) => {
      const bad = body.messages.find((m: any) => !KINDS.includes(m.kind) || typeof m.text !== "string");
      if (bad !== undefined) {
        throw new Error("not a message to log: " + JSON.stringify(bad).slice(0, 200));
      }
      return { ids: Memory.push(mem, body.messages.map((m: any) => ({ kind: m.kind, text: m.text }))).map((r: any) => r.i) };
    },
    tool: async (body) => {
      if (!MEMORY_TOOLS.includes(body.name)) {
        return { error: "no tool " + body.name };
      }
      return Tools.call(tools, "main", body.name, body.args ?? {}, new AbortController().signal, crypto.randomUUID());
    },
    settle: async () => {
      const why = await settle_all();
      if (why !== null || problems.length > 0) {
        return { error: [why, ...problems].filter((p) => p !== null).join("; ") };
      }
      if (!turned) {
        return { error: "the agent never asked for its turn (the harness binding did not load, or could not reach " + SOCKET + ")" };
      }
      return { count: mem.count };
    },
    export: () => write_export(),
    stop: () => {
      setTimeout(async () => {
        await Disk.synced();
        Memory.stop(mem);
        server.stop(true);
        fs.rmSync(SOCKET, { force: true });
        process.exit(0);
      }, 0);
      return { stopping: true };
    },
  };

  fs.rmSync(SOCKET, { force: true });
  const server = Bun.serve({
    unix: SOCKET,
    idleTimeout: 0,
    async fetch(req) {
      const route = routes[new URL(req.url).pathname.slice(1)];
      if (route === undefined || req.method !== "POST") {
        return Response.json({ error: "no such call" }, { status: 404 });
      }
      try {
        const body = await req.json().catch(() => ({}));
        return Response.json(await route(body));
      } catch (err: any) {
        console.error(err?.stack ?? err);
        problems.push(String(err?.message ?? err));
        return Response.json({ error: String(err?.message ?? err) }, { status: 500 });
      }
    },
  });
  console.error("uniichat host: " + mem.count + " messages in " + STATE + ", serving " + SOCKET + ", params " + JSON.stringify(PARAMS));
}

const code = await main();
if (code >= 0) {
  process.exit(code);
}
