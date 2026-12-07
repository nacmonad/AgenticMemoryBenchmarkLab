// The model transport UniiChat's memory uses, pointed at the lab's gateway.
//
// Upstream Memory.ts asks its compactions through AskAI.ask (upstream/AskAI.ts), which
// speaks Anthropic Messages or OpenAI Responses to the vendors' own URLs with the
// vendors' keys. Inside the lab a memory system may only reach the gateway, which
// speaks OpenAI chat completions and hands out a token per component. So load.ts
// redirects every import of ./AskAI.ts from the vendored code to this file, and this
// file implements the one function the memory calls, with the same contract:
//
//   AskAI.ask(ask, on) -> Call { send, stop, done: Promise<End>, move }
//   End: ok (answered), text (the answer, or why not), left (messages never taken),
//        stop: "fail" (the model answered but failed: a refusal), "lost" (we stopped
//        it), "down" (the service did not answer).
//
// What goes over the wire: system = ask.system (for a compaction, UniiChat's own
// prompt.txt, as upstream sends it); one user message = the text of ask.blocks joined
// in order (the view up to the node, then the "Compaction:" task). The cache marks on
// blocks are Anthropic cache breakpoints and have no chat-completions equivalent; they
// are dropped. The model is MEMLAB_MODEL, not the pick's (the gateway pins one model).
//
// Deviation from upstream, on purpose: a "patient" call (every compaction) upstream
// asks again every 60 s for as long as the vendor is down, so an outage only delays a
// summary. Here that would hide a broken gateway or a spent budget behind an endless
// wait. Instead a call that got no answer, a 5xx or a 429 is asked again -- after the
// server's Retry-After if it sent one, else after a wait doubling from 2 s up to
// upstream's 60 s -- until half of settle_timeout_sec has passed; a spent budget or any
// other 4xx is not asked again. A call that gives up is reported through onFatal(): the
// host holds the memory's side (as upstream does when its payer refuses), so settle()
// answers with the reason and the session's memory step fails loudly instead of hanging
// or silently writing clipped summaries.
//
// An answer cut at the output limit (finish_reason "length") is a failed try with
// stop "fail", as upstream's wires treat a max-tokens stop: the node is then its source
// clipped (Memory.build).

import type { Ask, Call, End, Event, Say } from "../upstream/AskAI.ts";

const FIRST_WAIT_MS = 2000;
const MOST_WAIT_MS = 60_000;
const TIMEOUT_MS = 600_000;

// how long a call may keep asking: half the session's settle_timeout_sec
const PARAMS = JSON.parse(process.env.MEMLAB_MEMSYS_PARAMS || "{}");
const RETRY_BUDGET_MS = ((PARAMS.settle_timeout_sec ?? 600) * 1000) / 2;

// set by the host: called once per call that gave up (see above)
let fatal: (why: string) => void = () => {};

export function onFatal(report: (why: string) => void): void {
  fatal = report;
}

export namespace AskAI {

  export function ask(ask: Ask, _on: (ev: Event) => void): Call {
    const halt = new AbortController();
    const left: Say[] = [];
    const done = AskAI.run(ask, halt.signal).then((end) => ({ ...end, left }));
    return {
      send: (say: Say) => left.push(say),
      stop: () => halt.abort(),
      done,
      move: () => {
        throw new Error("moving a call to another process is not supported here");
      },
    };
  }

  // tries till answered, refused, stopped or out of time (RETRY_BUDGET_MS)
  export async function run(ask: Ask, signal: AbortSignal): Promise<Omit<End, "left">> {
    const began = Date.now();
    for (let k = 1; ; k++) {
      if (signal.aborted) {
        return { ok: false, text: "Stopped.", stop: "lost" };
      }
      const got = await AskAI.once(ask, signal);
      if (got.ok || got.stop === "fail" || got.again === undefined || signal.aborted) {
        if (!got.ok && got.stop !== "fail" && !signal.aborted) {
          fatal(got.text);
        }
        return { ok: got.ok, text: got.text, stop: signal.aborted ? "lost" : got.stop };
      }
      const wait = got.again ?? Math.min(FIRST_WAIT_MS * 2 ** (k - 1), MOST_WAIT_MS);
      if (Date.now() + wait - began > RETRY_BUDGET_MS) {
        fatal(got.text + " (gave up after " + k + " tries in " + Math.round((Date.now() - began) / 1000) + " s)");
        return { ok: false, text: got.text, stop: "down" };
      }
      await nap(wait, signal);
    }
  }

  // one request; again: worth asking again (no answer, a 5xx, a 429), after that many
  // ms if the server said (Retry-After), else null: after the caller's backoff
  export async function once(ask: Ask, signal: AbortSignal): Promise<Omit<End, "left"> & { again?: number | null }> {
    const base = (process.env.MEMLAB_MODEL_BASE_URL ?? "").replace(/\/$/, "");
    const body = {
      model: process.env.MEMLAB_MODEL,
      messages: [
        { role: "system", content: ask.system },
        { role: "user", content: ask.blocks.map((b) => b.text).join("") },
      ],
    };
    let res: Response;
    try {
      res = await fetch(base + "/chat/completions", {
        method: "POST",
        headers: { "content-type": "application/json", authorization: "Bearer " + process.env.MEMLAB_MODEL_TOKEN },
        body: JSON.stringify(body),
        signal: AbortSignal.any([signal, AbortSignal.timeout(TIMEOUT_MS)]),
      });
    } catch (err: any) {
      return { ok: false, text: "no answer from " + base + ": " + (err?.message ?? err), stop: "down", again: null };
    }
    const raw = await res.text().catch(() => "");
    if (!res.ok) {
      const spent = raw.includes("memlab_budget_exhausted");
      const text = "HTTP " + res.status + ": " + raw.slice(0, 500);
      if (spent || (res.status !== 429 && res.status < 500)) {
        return { ok: false, text, stop: "down" };
      }
      return { ok: false, text, stop: "down", again: retry_after(res.headers.get("retry-after")) };
    }
    let choice: any;
    try {
      choice = JSON.parse(raw).choices?.[0];
    } catch {
      return { ok: false, text: "unreadable answer: " + raw.slice(0, 200), stop: "down", again: null };
    }
    if (choice?.finish_reason === "content_filter" || choice?.finish_reason === "length") {
      return { ok: false, text: "the answer stopped: " + choice.finish_reason, stop: "fail" };
    }
    return { ok: true, text: String(choice?.message?.content ?? "") };
  }

}

// Retry-After in ms: delta-seconds or an HTTP date; null: absent or unreadable
function retry_after(value: string | null): number | null {
  if (value === null) {
    return null;
  }
  const ms = /^\d+$/.test(value.trim()) ? Number(value) * 1000 : Date.parse(value) - Date.now();
  return Number.isFinite(ms) ? Math.max(0, ms) : null;
}

function nap(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((ok) => {
    const timer = setTimeout(ok, ms);
    signal.addEventListener("abort", () => (clearTimeout(timer), ok()), { once: true });
  });
}
