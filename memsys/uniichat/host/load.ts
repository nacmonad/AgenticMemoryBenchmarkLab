// Loads UniiChat's vendored code (../upstream, unmodified) with one change: its
// imports of ./AskAI.ts resolve to ./askai-gateway.ts, the transport that talks to the
// lab's gateway. Everything else (Memory.ts, Tools.ts and what they import) runs as
// upstream wrote it. Import the upstream modules only through this file, after
// setting the environment Config.ts reads at load (UNII_DIR).

import { plugin } from "bun";
import * as path from "node:path";

const UPSTREAM = path.resolve(import.meta.dir, "../upstream");
const SHIM = path.resolve(import.meta.dir, "askai-gateway.ts");

plugin({
  name: "memlab-askai-gateway",
  setup(build) {
    build.onResolve({ filter: /^\.\/AskAI\.ts$/ }, (args) =>
      path.dirname(args.importer) === UPSTREAM ? { path: SHIM } : undefined,
    );
  },
});

export const { Memory } = await import("../upstream/Memory.ts");
export const { Tools, MASTER } = await import("../upstream/Tools.ts");
export const { Disk } = await import("../upstream/Disk.ts");
export const { onFatal } = await import("./askai-gateway.ts");
