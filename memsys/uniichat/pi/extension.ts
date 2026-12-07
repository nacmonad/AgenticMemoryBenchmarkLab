// UniiChat's memory attached to Pi. The memory itself runs in the host process
// (../host/main.ts, upstream Memory.ts); this extension is the binding:
//
// - The session's first user message becomes what UniiChat sends as a turn's user
//   message: the view of the whole chat so far (one line per message or per merged
//   run of messages), then "Turn: the user's new message:", then the message. It is
//   computed once, at the first model call, and the same text is used on every call of
//   the session (the 'context' hook rewrites the outgoing copy, not Pi's session log).
//   Pi's own system prompt is kept; prompt.md (UniiChat's explanation of the view) is
//   appended to it by the harness.
// - Everything the session says is logged into the memory as it happens, in UniiChat's
//   kinds, as upstream Server.ts logs a turn: a reply's text blocks joined and trimmed
//   as one "unii" (upstream Anthropic.entries); each tool call, once its result is in,
//   as "tool" (name + " " + JSON arguments) followed by its result as "echo" ("error: "
//   first if it failed). Thinking is not logged (upstream shows it, never logs it). A
//   reply that failed (stopReason error or aborted) is not logged, nor its tool calls:
//   upstream drops what a failed try streamed. The user's message is logged by /turn.
// - zoom and date are registered with upstream's own names, descriptions and schemas
//   (fetched from the host, which takes them from upstream Tools.ts) and run there.
//
// Every call to the host is awaited, so the log keeps the session's order. A host
// failure throws; the session's memory steps (settle) then fail too, so a broken
// memory shows as a memory-system error rather than as a low score.

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import * as http from "node:http";

const SOCKET = process.env.MEMLAB_UNII_SOCKET ?? "/tmp/memlab-uniichat.sock";

function host(what: string, body: object): Promise<any> {
  return new Promise((resolve, reject) => {
    const req = http.request({ socketPath: SOCKET, path: "/" + what, method: "POST", headers: { "content-type": "application/json" } }, (res) => {
      let data = "";
      res.setEncoding("utf8");
      res.on("data", (piece) => (data += piece));
      res.on("end", () => {
        try {
          const out = JSON.parse(data);
          out.error === undefined ? resolve(out) : reject(new Error("uniichat memory: " + out.error));
        } catch (err) {
          reject(err);
        }
      });
    });
    req.on("error", (err) => reject(new Error("uniichat memory host unreachable at " + SOCKET + ": " + err.message)));
    req.end(JSON.stringify(body));
  });
}

function text_of(content: unknown): string {
  if (typeof content === "string") {
    return content;
  }
  return (content as any[]).map((part) => (part.type === "text" ? part.text : "[" + part.type + "]")).join("\n");
}

export default async function (pi: ExtensionAPI) {
  const { tools } = await host("tools", {});
  for (const spec of tools) {
    pi.registerTool({
      name: spec.name,
      label: spec.name,
      description: spec.info,
      parameters: spec.schema,
      async execute(_id: string, args: object) {
        const out = await host("tool", { name: spec.name, args });
        return { content: [{ type: "text", text: out.text }], details: {}, isError: out.fail === true };
      },
    } as any);
  }

  let turn: string | null = null;
  pi.on("context", async (event) => {
    const messages = event.messages as any[];
    const k = messages.findIndex((m) => m.role === "user");
    if (k < 0) {
      return;
    }
    turn ??= (await host("turn", { text: text_of(messages[k].content) })).text as string;
    const images = typeof messages[k].content === "string" ? [] : messages[k].content.filter((p: any) => p.type !== "text");
    messages[k] = { ...messages[k], content: [{ type: "text", text: turn }, ...images] };
    return { messages };
  });

  // tool calls wait for their results, as upstream logs a call with its result
  const calls = new Map<string, string>();
  pi.on("message_end", async (event) => {
    const message = event.message as any;
    if (message.role === "assistant") {
      if (message.stopReason === "error" || message.stopReason === "aborted") {
        return;
      }
      for (const p of message.content.filter((p: any) => p.type === "toolCall")) {
        calls.set(p.id, p.name + " " + JSON.stringify(p.arguments ?? {}));
      }
      const says = message.content.filter((p: any) => p.type === "text").map((p: any) => p.text).join("").trim();
      if (says !== "") {
        await host("push", { messages: [{ kind: "unii", text: says }] });
      }
    } else if (message.role === "toolResult") {
      const call = calls.get(message.toolCallId);
      calls.delete(message.toolCallId);
      const echo = (message.isError ? "error: " : "") + (text_of(message.content) || "(no output)");
      await host("push", { messages: [...(call === undefined ? [] : [{ kind: "tool", text: call }]), { kind: "echo", text: echo }] });
    }
  });

  // calls left without a result (the run was stopped) are logged as they are
  pi.on("agent_end", async () => {
    if (calls.size > 0) {
      await host("push", { messages: [...calls.values()].map((text) => ({ kind: "tool", text })) });
      calls.clear();
    }
  });
}
