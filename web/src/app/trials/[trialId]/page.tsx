import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, ShieldCheck, AlertTriangle, CheckCircle2, XCircle, GitFork } from "lucide-react";
import { loadSummary, loadTrial } from "@/lib/data";

export function generateStaticParams() {
  return loadSummary().trials.map((t) => ({ trialId: t.trial_id }));
}

function DiffBlock({ diff }: { diff: string }) {
  return (
    <pre className="mt-2 max-h-72 overflow-auto rounded-lg border border-slate-800 bg-[#05070c] p-3 font-mono text-[11px] leading-relaxed">
      {diff.split("\n").map((line, i) => {
        const cls = line.startsWith("+") && !line.startsWith("+++")
          ? "text-emerald-300 bg-emerald-500/10"
          : line.startsWith("-") && !line.startsWith("---")
            ? "text-rose-300 bg-rose-500/10"
            : line.startsWith("@@")
              ? "text-sky-300"
              : "text-slate-400";
        return (
          <div key={i} className={`px-1 ${cls}`}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}

export default async function TrialForensicsPage({
  params,
}: {
  params: Promise<{ trialId: string }>;
}) {
  const { trialId } = await params;
  const trial = loadTrial(decodeURIComponent(trialId));
  if (!trial) notFound();

  return (
    <div className="mx-auto max-w-6xl px-4 py-10 sm:px-6 lg:px-8">
      <Link
        href="/arena"
        className="inline-flex items-center gap-1.5 font-mono text-xs text-slate-400 hover:text-white"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        Back to Arena
      </Link>

      {/* Header */}
      <div className="mt-4 flex flex-wrap items-start justify-between gap-4 border-b border-slate-800 pb-6">
        <div>
          <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
            <span className="rounded bg-slate-800 px-2 py-0.5 text-emerald-300">
              {trial.benchmark} / {trial.variant}
            </span>
            <span className="rounded bg-slate-800 px-2 py-0.5 text-slate-300">
              {trial.category}
            </span>
            <span className="rounded border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-sky-300">
              {trial.verification_tier}
            </span>
          </div>
          <h1 className="mt-2 font-mono text-xl font-bold text-white sm:text-2xl">
            {trial.trial_id}
          </h1>
          <p className="mt-1 font-mono text-xs text-slate-400">
            condition={trial.condition} · memsys={trial.memsys_name} ({trial.memsys_tree_hash.slice(0, 12)})
            · harness={trial.harness}
            {trial.probe_harness !== trial.harness ? ` → ${trial.probe_harness}` : ""} · model=
            {trial.model}
          </p>
        </div>

        <div className="flex items-center gap-2">
          {trial.grade_status === "grader_error" ? (
            <span className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 font-mono text-xs font-bold text-amber-300">
              <AlertTriangle className="h-4 w-4" />
              GRADER ERROR
            </span>
          ) : trial.correct === 1 ? (
            <span className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-2 font-mono text-xs font-bold text-emerald-300">
              <CheckCircle2 className="h-4 w-4" />
              CORRECT
            </span>
          ) : trial.correct === 0 ? (
            <span className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-2 font-mono text-xs font-bold text-rose-300">
              <XCircle className="h-4 w-4" />
              WRONG / UNKNOWN
            </span>
          ) : (
            <span className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 font-mono text-xs text-slate-300">
              {trial.status.toUpperCase()}
            </span>
          )}
        </div>
      </div>

      {/* Integrity & Spend Strip */}
      <div className="mt-6 grid gap-4 sm:grid-cols-4">
        <div className="rounded-xl border border-slate-800 bg-[#0e131f] p-4 font-mono text-xs">
          <div className="text-slate-400">Agent + Memory Spend</div>
          <div className="mt-1 text-lg font-bold text-amber-300">
            {trial.total_inference_diem.toFixed(5)} DIEM
          </div>
          <div className="mt-1 text-[10px] text-slate-500">
            agent={trial.agent_diem.toFixed(5)} · mem={trial.memory_diem.toFixed(5)} · grader=
            {trial.grader_diem.toFixed(5)}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-[#0e131f] p-4 font-mono text-xs">
          <div className="text-slate-400">Tokens &amp; Cache</div>
          <div className="mt-1 text-lg font-bold text-white">
            {(trial.agent_tokens + trial.memory_tokens).toLocaleString()}
          </div>
          <div className="mt-1 text-[10px] text-slate-500">
            cached={trial.cached_tokens.toLocaleString()} · grader={trial.grader_tokens.toLocaleString()}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-[#0e131f] p-4 font-mono text-xs">
          <div className="text-slate-400">Security &amp; Notary Proof</div>
          <div className="mt-1 flex items-center gap-2 text-sm font-bold">
            <span className={trial.leak_clean ? "text-emerald-400" : "text-rose-400"}>
              {trial.leak_clean ? "Leak Clean" : "LEAK DETECTED"}
            </span>
            <span className="text-slate-600">|</span>
            <span className={trial.chain_verified ? "text-sky-400" : "text-slate-500"}>
              {trial.chain_verified ? "Chain ✓" : "Unverified"}
            </span>
          </div>
          <div className="mt-1 text-[10px] text-slate-500">
            sandbox={trial.sandbox_kind} (isolated={trial.sandbox_isolated ? "yes" : "no"})
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-[#0e131f] p-4 font-mono text-xs">
          <div className="text-slate-400">Memory Footprint</div>
          <div className="mt-1 text-lg font-bold text-white">
            {trial.max_memory_bytes.toLocaleString()} B
          </div>
          <div className="mt-1 text-[10px] text-slate-500">
            {trial.max_memory_files} file(s) · {trial.sessions.length} session(s)
          </div>
        </div>
      </div>

      {trial.forked_from_trial && (
        <div className="mt-4 flex items-center gap-2 rounded-lg border border-sky-500/30 bg-sky-500/10 px-4 py-2.5 font-mono text-xs text-sky-200">
          <GitFork className="h-4 w-4 shrink-0" />
          <span>
            Forked from study trial <strong>{trial.forked_from_trial}</strong> (snapshot{" "}
            <code>{trial.forked_from_snapshot?.slice(0, 12)}</code>) — excluded from independent
            replicate counts.
          </span>
        </div>
      )}

      {/* Grader Diagnostics */}
      {trial.grade && (
        <section className="mt-8 rounded-xl border border-slate-800 bg-[#0e131f] p-6">
          <h2 className="text-sm font-semibold text-white">Grader Diagnostics</h2>
          {trial.grade.grader_error && (
            <div className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 font-mono text-xs text-amber-200">
              <strong>Grader Error:</strong> {trial.grade.grader_error}
            </div>
          )}
          <div className="mt-4 grid gap-4 md:grid-cols-2">
            <div className="space-y-2 rounded-lg border border-slate-800 bg-[#090d16] p-4 text-xs">
              <div className="font-mono text-[11px] uppercase text-slate-400">Question</div>
              <p className="leading-relaxed text-slate-200">{trial.grade.question_text}</p>
              <div className="pt-2 font-mono text-[11px] text-slate-400">
                eval={trial.grade.eval_function} · output_valid={trial.grade.output_valid} (
                {trial.grade.output_status}) · context_items={trial.grade.memory_context_items} (
                {trial.grade.memory_context_tokens} tok via {trial.grade.context_token_counter})
              </div>
            </div>

            <div className="space-y-2 rounded-lg border border-slate-800 bg-[#090d16] p-4 font-mono text-xs">
              <div className="text-[11px] uppercase text-slate-400">Reader &amp; Judge Output</div>
              <div className="text-slate-300">
                <span className="text-slate-500">reader ({trial.grade.reader.model}):</span>{" "}
                <span className="text-emerald-300">
                  {trial.grade.reader.response_boxed || "(empty)"}
                </span>
              </div>
              {trial.grade.spans_valid.length > 0 && (
                <div className="text-[11px] text-slate-400">
                  valid spans:{" "}
                  {trial.grade.spans_valid
                    .map((s) => `${s.trajectory_id}[${s.start_state_index}..${s.end_state_index}]`)
                    .join(", ")}
                </div>
              )}
              {trial.grade.judge && (
                <div className="mt-2 border-t border-slate-800 pt-2 text-[11px] text-slate-300">
                  <div className="text-slate-500">judge ({trial.grade.judge.model}):</div>
                  {trial.grade.judge.calls.map((c, idx) => (
                    <div key={idx} className="mt-1 text-slate-200">
                      {c.raw}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </section>
      )}

      {/* Session Checkpoint Timeline & Memory Diffs */}
      <section className="mt-8 space-y-4">
        <h2 className="text-sm font-semibold text-white">
          Session Checkpoint Timeline &amp; Memory Diffs
        </h2>
        {trial.sessions.map((s) => (
          <div
            key={s.session_index}
            className="rounded-xl border border-slate-800 bg-[#0e131f] p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2.5 font-mono text-xs">
                <span className="rounded bg-slate-800 px-2 py-0.5 font-bold text-white">
                  Session {s.session_index} ({s.kind})
                </span>
                <span className="text-slate-400">harness={s.harness}</span>
                <span
                  className={
                    s.status === "finished" ? "text-emerald-400" : "text-amber-400"
                  }
                >
                  {s.status}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-400">
                <span>
                  timings: start={s.start_ms}ms · harness={s.harness_ms}ms · settle={s.settle_ms}ms
                  · export={s.export_ms}ms
                </span>
                {s.output_snapshot_hash && (
                  <span className="inline-flex items-center gap-1 text-sky-300">
                    <ShieldCheck className="h-3 w-3" />
                    snap:{s.output_snapshot_hash.slice(0, 10)}
                  </span>
                )}
              </div>
            </div>

            {s.chain_head && (
              <div className="mt-2 font-mono text-[10px] text-slate-500">
                gateway_session={s.gateway_session_id} · chain_head={s.chain_head}
              </div>
            )}

            {s.memory_diff && s.memory_diff.trim().length > 0 && (
              <div className="mt-3">
                <div className="font-mono text-[10px] uppercase text-slate-400">
                  Memory Diff (Session {s.session_index - 1} → {s.session_index})
                </div>
                <DiffBlock diff={s.memory_diff} />
              </div>
            )}

            {s.memory_export_preview && s.memory_export_preview.trim().length > 0 && (
              <details className="mt-3">
                <summary className="cursor-pointer font-mono text-[11px] text-slate-400 hover:text-slate-200">
                  Show /memlab/memory-export.txt ({s.memory_bytes} B, {s.memory_files} files)
                </summary>
                <pre className="mt-2 max-h-64 overflow-auto rounded-lg border border-slate-800 bg-[#05070c] p-3 font-mono text-[11px] text-slate-300">
                  {s.memory_export_preview}
                </pre>
              </details>
            )}
          </div>
        ))}
      </section>
    </div>
  );
}
