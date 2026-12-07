import { loadSummary } from "@/lib/data";
import { ArenaClient } from "@/components/ArenaClient";

export default function ArenaPage() {
  const summary = loadSummary();
  return (
    <div className="mx-auto max-w-7xl px-4 py-10 sm:px-6 lg:px-8">
      <div className="mb-8 flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
        <div>
          <div className="font-mono text-xs uppercase tracking-widest text-emerald-400">
            MemoryBenchmark Arena
          </div>
          <h1 className="mt-1 text-3xl font-bold text-white">Leaderboard &amp; Analytics</h1>
        </div>
        <div className="font-mono text-xs text-slate-400">
          Snapshot generated: {summary.generated_at}
        </div>
      </div>

      <ArenaClient summary={summary} />
    </div>
  );
}
