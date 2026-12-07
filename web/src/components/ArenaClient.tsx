"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { ShieldCheck, AlertTriangle, ArrowUpRight, Filter, ArrowLeftRight } from "lucide-react";
import type { SummaryData, LeaderboardRow, ParetoPoint } from "@/lib/data";

function TierBadge({ tier }: { tier: string }) {
  const styles: Record<string, string> = {
    Official: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
    Notarized: "border-sky-500/40 bg-sky-500/15 text-sky-300",
    "Self-Reported": "border-slate-600/60 bg-slate-800/80 text-slate-300",
  };
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold ${
        styles[tier] ?? styles["Self-Reported"]
      }`}
    >
      <ShieldCheck className="h-2.5 w-2.5" />
      {tier}
    </span>
  );
}

function ParetoChart({ points }: { points: ParetoPoint[] }) {
  const [hovered, setHovered] = useState<ParetoPoint | null>(null);
  const width = 760;
  const height = 280;
  const padL = 56;
  const padR = 28;
  const padT = 24;
  const padB = 42;

  const maxDiem = Math.max(0.01, ...points.map((p) => p.mean_diem)) * 1.15;
  const xOf = (d: number) => padL + (d / maxDiem) * (width - padL - padR);
  const yOf = (acc: number) => padT + ((100 - acc) / 100) * (height - padT - padB);

  const floorPt = points.find((p) => p.condition === "none" && p.variant === "mem");
  const rawPt = points.find((p) => p.variant === "raw");

  return (
    <div className="rounded-xl border border-slate-800 bg-[#0e131f] p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-white">
            Accuracy vs. Inference Cost (Pareto Frontier)
          </h2>
          <p className="text-xs text-slate-400">
            Higher &amp; further left wins — accuracy per DIEM across agent + memory spend.
          </p>
        </div>
        <div className="flex items-center gap-4 font-mono text-[11px] text-slate-400">
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" /> mem (under test)
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-400" /> raw (Codex ceiling)
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-slate-400" /> none (floor)
          </span>
        </div>
      </div>

      {points.length === 0 ? (
        <div className="flex h-48 items-center justify-center rounded-lg border border-dashed border-slate-800 font-mono text-xs text-slate-500">
          No graded trials match current filters.
        </div>
      ) : (
        <div className="relative overflow-x-auto">
          <svg viewBox={`0 0 ${width} ${height}`} className="w-full min-w-[540px]">
            {/* Gridlines */}
            {[0, 25, 50, 75, 100].map((tick) => {
              const y = yOf(tick);
              return (
                <g key={tick}>
                  <line
                    x1={padL}
                    x2={width - padR}
                    y1={y}
                    y2={y}
                    stroke="rgba(148,163,184,0.12)"
                    strokeDasharray="3 3"
                  />
                  <text
                    x={padL - 8}
                    y={y + 4}
                    textAnchor="end"
                    fill="#94a3b8"
                    fontSize="10"
                    fontFamily="monospace"
                  >
                    {tick}%
                  </text>
                </g>
              );
            })}

            {/* Reference lines */}
            {floorPt && (
              <line
                x1={padL}
                x2={width - padR}
                y1={yOf(floorPt.accuracy_pct)}
                y2={yOf(floorPt.accuracy_pct)}
                stroke="rgba(148,163,184,0.45)"
                strokeDasharray="6 4"
              />
            )}
            {rawPt && (
              <line
                x1={padL}
                x2={width - padR}
                y1={yOf(rawPt.accuracy_pct)}
                y2={yOf(rawPt.accuracy_pct)}
                stroke="rgba(251,191,36,0.45)"
                strokeDasharray="6 4"
              />
            )}

            {/* Axes */}
            <line x1={padL} x2={padL} y1={padT} y2={height - padB} stroke="#475569" />
            <line
              x1={padL}
              x2={width - padR}
              y1={height - padB}
              y2={height - padB}
              stroke="#475569"
            />
            <text
              x={(padL + width - padR) / 2}
              y={height - 10}
              textAnchor="middle"
              fill="#94a3b8"
              fontSize="11"
              fontFamily="monospace"
            >
              Mean Inference Cost per Question (DIEM)
            </text>

            {/* Points */}
            {points.map((pt, idx) => {
              const cx = xOf(pt.mean_diem);
              const cy = yOf(pt.accuracy_pct);
              const color =
                pt.variant === "raw"
                  ? "#fbbf24"
                  : pt.condition === "none"
                    ? "#94a3b8"
                    : "#34d399";
              const isHov = hovered?.label === pt.label && hovered?.benchmark === pt.benchmark;
              return (
                <g
                  key={`${pt.benchmark}-${pt.label}-${idx}`}
                  className="cursor-pointer"
                  onMouseEnter={() => setHovered(pt)}
                  onMouseLeave={() => setHovered(null)}
                >
                  <circle
                    cx={cx}
                    cy={cy}
                    r={isHov ? 8 : 6}
                    fill={color}
                    fillOpacity={0.9}
                    stroke="#07090f"
                    strokeWidth={2}
                  />
                  <text
                    x={cx + 10}
                    y={cy + 3}
                    fill="#e2e8f0"
                    fontSize="10"
                    fontFamily="monospace"
                  >
                    {pt.label}
                  </text>
                </g>
              );
            })}
          </svg>

          {hovered && (
            <div className="mt-2 flex flex-wrap items-center gap-4 rounded-lg border border-slate-700 bg-slate-900/95 px-3 py-2 font-mono text-xs text-slate-200">
              <span className="font-semibold text-emerald-300">{hovered.label}</span>
              <span>Accuracy: {hovered.accuracy_pct.toFixed(1)}%</span>
              <span>Mean Cost: {hovered.mean_diem.toFixed(5)} DIEM</span>
              <span>n={hovered.graded_trials}</span>
              <span>Harness: {hovered.harness}</span>
              <span>Tier: {hovered.verification_tier}</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function ArenaClient({ summary }: { summary: SummaryData }) {
  const [benchmarkFilter, setBenchmarkFilter] = useState<string>("all");
  const [variantFilter, setVariantFilter] = useState<string>("all");
  const [tierFilter, setTierFilter] = useState<string>("all");
  const [includeNonComparable, setIncludeNonComparable] = useState<boolean>(true);

  const benchmarks = useMemo(
    () => Array.from(new Set(summary.leaderboard.map((r) => r.benchmark))).sort(),
    [summary.leaderboard]
  );

  const filteredLeaderboard = useMemo(() => {
    return summary.leaderboard.filter((row: LeaderboardRow) => {
      if (benchmarkFilter !== "all" && row.benchmark !== benchmarkFilter) return false;
      if (variantFilter !== "all" && row.variant !== variantFilter) return false;
      if (tierFilter !== "all" && row.verification_tier !== tierFilter) return false;
      if (!includeNonComparable && row.comparable_to_upstream !== 1) return false;
      return true;
    });
  }, [summary.leaderboard, benchmarkFilter, variantFilter, tierFilter, includeNonComparable]);

  const filteredPareto = useMemo(() => {
    return summary.pareto.filter((p) => {
      if (benchmarkFilter !== "all" && p.benchmark !== benchmarkFilter) return false;
      if (variantFilter !== "all" && p.variant !== variantFilter) return false;
      if (tierFilter !== "all" && p.verification_tier !== tierFilter) return false;
      return true;
    });
  }, [summary.pareto, benchmarkFilter, variantFilter, tierFilter]);

  const filteredCategories = useMemo(() => {
    return summary.category_breakdown.filter((c) => {
      if (benchmarkFilter !== "all" && c.benchmark !== benchmarkFilter) return false;
      if (variantFilter !== "all" && c.variant !== variantFilter) return false;
      return true;
    });
  }, [summary.category_breakdown, benchmarkFilter, variantFilter]);

  return (
    <div className="space-y-6">
      {/* Filter Bar */}
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-[#0e131f] p-4">
        <div className="flex items-center gap-1.5 font-mono text-xs uppercase text-slate-400">
          <Filter className="h-3.5 w-3.5" />
          <span>Filters:</span>
        </div>

        <select
          value={benchmarkFilter}
          onChange={(e) => setBenchmarkFilter(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100"
        >
          <option value="all">All Benchmarks</option>
          {benchmarks.map((b) => (
            <option key={b} value={b}>
              {b}
            </option>
          ))}
        </select>

        <select
          value={variantFilter}
          onChange={(e) => setVariantFilter(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100"
        >
          <option value="all">All Variants (mem + raw)</option>
          <option value="mem">mem (memory only)</option>
          <option value="raw">raw (Codex ceiling)</option>
        </select>

        <select
          value={tierFilter}
          onChange={(e) => setTierFilter(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100"
        >
          <option value="all">All Verification Tiers</option>
          <option value="Official">Official</option>
          <option value="Notarized">Notarized</option>
          <option value="Self-Reported">Self-Reported</option>
        </select>

        <label className="ml-auto flex cursor-pointer items-center gap-2 text-xs text-slate-300">
          <input
            type="checkbox"
            checked={includeNonComparable}
            onChange={(e) => setIncludeNonComparable(e.target.checked)}
            className="rounded border-slate-600 bg-slate-900 text-emerald-500"
          />
          <span>Include synthetic / trimmed / custom-reader runs</span>
        </label>
      </div>

      {/* Pareto Chart */}
      <ParetoChart points={filteredPareto} />

      {/* Leaderboard Table */}
      <div className="overflow-hidden rounded-xl border border-slate-800 bg-[#0e131f]">
        <div className="border-b border-slate-800 px-5 py-4">
          <h2 className="text-sm font-semibold text-white">Memory System Leaderboard</h2>
          <p className="text-xs text-slate-400">
            Forked probes are excluded from independent replicate counts. Grader errors are surfaced explicitly.
          </p>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 bg-[#0a0e18] font-mono text-[11px] uppercase text-slate-400">
              <tr>
                <th className="px-4 py-3">#</th>
                <th className="px-4 py-3">Condition / Family</th>
                <th className="px-4 py-3">Benchmark</th>
                <th className="px-4 py-3">Harness / Model</th>
                <th className="px-4 py-3 text-right">Accuracy</th>
                <th className="px-4 py-3 text-right">Valid Out</th>
                <th className="px-4 py-3 text-right">Mean DIEM</th>
                <th className="px-4 py-3 text-right">Cache Hit</th>
                <th className="px-4 py-3 text-right">Mem Size</th>
                <th className="px-4 py-3">Trust / Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {filteredLeaderboard.length === 0 ? (
                <tr>
                  <td colSpan={10} className="px-4 py-10 text-center font-mono text-slate-500">
                    No rows match current filters.
                  </td>
                </tr>
              ) : (
                filteredLeaderboard.map((r, i) => {
                  const acc = r.accuracy !== null ? `${(r.accuracy * 100).toFixed(1)}%` : "—";
                  const validPct =
                    r.total_trials > 0
                      ? `${((r.valid_outputs / r.total_trials) * 100).toFixed(0)}%`
                      : "—";
                  const isHandoff = r.harness !== r.probe_harness;
                  return (
                    <tr
                      key={`${r.benchmark}-${r.variant}-${r.condition}-${r.model}-${i}`}
                      className="transition hover:bg-slate-800/30"
                    >
                      <td className="px-4 py-3 font-mono text-slate-500">{i + 1}</td>
                      <td className="px-4 py-3">
                        <div className="font-semibold text-white">{r.condition}</div>
                        <div className="font-mono text-[10px] text-slate-400">
                          family: {r.memsys_family}
                        </div>
                      </td>
                      <td className="px-4 py-3 font-mono">
                        <span className="text-slate-200">{r.benchmark}</span>
                        <span
                          className={`ml-1.5 rounded px-1.5 py-0.5 text-[10px] ${
                            r.variant === "raw"
                              ? "bg-amber-500/15 text-amber-300"
                              : "bg-emerald-500/15 text-emerald-300"
                          }`}
                        >
                          {r.variant}
                        </span>
                      </td>
                      <td className="px-4 py-3 font-mono text-[11px] text-slate-300">
                        <div className="flex items-center gap-1">
                          <span>{r.harness}</span>
                          {isHandoff && (
                            <>
                              <ArrowLeftRight className="h-3 w-3 text-rose-400" />
                              <span className="text-rose-300">{r.probe_harness}</span>
                            </>
                          )}
                        </div>
                        <div className="text-[10px] text-slate-500">{r.model}</div>
                      </td>
                      <td className="px-4 py-3 text-right font-mono">
                        <span className="text-sm font-bold text-emerald-400">{acc}</span>
                        <div className="text-[10px] text-slate-500">
                          {r.correct_trials}/{r.graded_trials}
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-slate-300">{validPct}</td>
                      <td className="px-4 py-3 text-right font-mono text-amber-300">
                        {(r.mean_diem ?? 0).toFixed(5)}
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-slate-300">
                        {((r.cache_hit_ratio ?? 0) * 100).toFixed(0)}%
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-slate-400">
                        {Math.round(r.mean_memory_bytes ?? 0)} B
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <TierBadge tier={r.verification_tier} />
                          {r.comparable_to_upstream === 0 && (
                            <span className="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                              non-paper
                            </span>
                          )}
                          {r.grader_errors > 0 && (
                            <span className="inline-flex items-center gap-0.5 rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 font-mono text-[10px] text-rose-300">
                              <AlertTriangle className="h-2.5 w-2.5" />
                              {r.grader_errors} err
                            </span>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Category Ability Breakdown */}
      <div className="rounded-xl border border-slate-800 bg-[#0e131f] p-5">
        <h2 className="text-sm font-semibold text-white">Ability &amp; Outcome Breakdown</h2>
        <p className="mt-1 text-xs text-slate-400">
          Separates Correct, Wrong, UNKNOWN, Invalid Output, Budget Exceeded, and Grader Error per category.
        </p>

        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {filteredCategories.map((c, idx) => {
            const pctCorrect = c.total > 0 ? (c.correct / c.total) * 100 : 0;
            const pctWrong = c.total > 0 ? (c.wrong / c.total) * 100 : 0;
            const pctUnk = c.total > 0 ? (c.unknown / c.total) * 100 : 0;
            const pctErr = c.total > 0 ? (c.grader_error / c.total) * 100 : 0;
            return (
              <div
                key={`${c.condition}-${c.variant}-${c.category}-${idx}`}
                className="rounded-lg border border-slate-800 bg-[#0a0e18] p-3.5"
              >
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-white">
                    {c.condition}{" "}
                    <span className="font-mono text-[10px] text-slate-400">({c.variant})</span>
                  </span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                    {c.category}
                  </span>
                </div>
                <div className="mt-2.5 flex h-2 w-full overflow-hidden rounded-full bg-slate-800">
                  <div style={{ width: `${pctCorrect}%` }} className="bg-emerald-400" />
                  <div style={{ width: `${pctUnk}%` }} className="bg-slate-400" />
                  <div style={{ width: `${pctWrong}%` }} className="bg-rose-400" />
                  <div style={{ width: `${pctErr}%` }} className="bg-amber-400" />
                </div>
                <div className="mt-2 flex flex-wrap gap-x-3 font-mono text-[10px] text-slate-400">
                  <span className="text-emerald-300">ok:{c.correct}</span>
                  <span className="text-slate-300">unk:{c.unknown}</span>
                  <span className="text-rose-300">wrong:{c.wrong}</span>
                  {c.grader_error > 0 && <span className="text-amber-300">err:{c.grader_error}</span>}
                  <span>n={c.total}</span>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Recent Trials Forensic Links */}
      <div className="overflow-hidden rounded-xl border border-slate-800 bg-[#0e131f]">
        <div className="border-b border-slate-800 px-5 py-4">
          <h2 className="text-sm font-semibold text-white">Recent Trials (Forensic Inspector)</h2>
          <p className="text-xs text-slate-400">
            Inspect session checkpoints, memory diffs, leak scans, hash-chain proofs, and grader responses.
          </p>
        </div>
        <div className="divide-y divide-slate-800/70">
          {summary.trials.slice(0, 20).map((t) => (
            <Link
              key={t.trial_id}
              href={`/trials/${encodeURIComponent(t.trial_id)}`}
              className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-xs transition hover:bg-slate-800/40"
            >
              <div className="flex flex-wrap items-center gap-2.5">
                <span
                  className={`h-2 w-2 rounded-full ${
                    t.correct === 1
                      ? "bg-emerald-400"
                      : t.grade_status === "grader_error"
                        ? "bg-amber-400"
                        : t.correct === 0
                          ? "bg-rose-400"
                          : "bg-slate-500"
                  }`}
                />
                <span className="font-mono font-semibold text-white">{t.trial_id}</span>
                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  {t.category}
                </span>
                <span className="font-mono text-[10px] text-slate-400">
                  {t.condition} · {t.variant}
                </span>
              </div>
              <div className="flex items-center gap-3 font-mono text-[11px] text-slate-400">
                <span>{t.total_inference_diem.toFixed(5)} DIEM</span>
                <span className={t.leak_clean ? "text-emerald-400" : "text-rose-400"}>
                  {t.leak_clean ? "leak=0" : "LEAK"}
                </span>
                <span className={t.chain_verified ? "text-sky-400" : "text-slate-500"}>
                  {t.chain_verified ? "chain✓" : "unverified"}
                </span>
                <ArrowUpRight className="h-3.5 w-3.5 text-slate-400" />
              </div>
            </Link>
          ))}
        </div>
      </div>
    </div>
  );
}
