import Link from "next/link";
import {
  ArrowRight,
  ShieldCheck,
  Coins,
  Server,
  GitBranch,
  FileCode2,
  ArrowLeftRight,
  Lock,
  Layers,
  Sparkles,
} from "lucide-react";
import { loadSummary } from "@/lib/data";

const PIPELINE_STEPS = [
  {
    step: "01",
    title: "Read-Only Study Mounts",
    desc: "LongMemEval-V2 haystacks are materialized once and bind-mounted read-only during study sessions — unmounted cleanly at probe.",
  },
  {
    step: "02",
    title: "Isolated Sandboxes",
    desc: "Docker (--network=none) & Bubblewrap enforce /memlab/memory as the sole cross-session channel, backed by adversarial canary leak scans.",
  },
  {
    step: "03",
    title: "Stateless Notary Gateway",
    desc: "Injects Venice keys, strips balance headers, prevents conversation forking, and signs per-session hash chains + $DIEM spend ledgers.",
  },
  {
    step: "04",
    title: "Checkpoint Resume & Fork",
    desc: "Every session snapshots /memlab/memory by SHA-256. A Venice 402 pauses cleanly and resumes at session k next epoch with zero lost study spend.",
  },
  {
    step: "05",
    title: "Hardened Host Grading",
    desc: "Gold answers never enter sandboxes. Upstream V2 readers & judges run host-side, surfacing grader errors separately from wrong answers.",
  },
];

const CONTRIBUTE_CARDS = [
  {
    icon: Coins,
    accent: "text-amber-400 border-amber-500/30 bg-amber-500/10",
    title: "Contribute $DIEM",
    desc: "Lend idle daily inference yield ($1/DIEM/day on Base) with zero principal loss and withdraw-whenever semantics.",
    href: "/contribute#diem",
  },
  {
    icon: Server,
    accent: "text-sky-400 border-sky-500/30 bg-sky-500/10",
    title: "Contribute Agent Runs",
    desc: "Run a community Docker worker against our Notary Gateway via Work Tickets — zero API keys ever touch your machine.",
    href: "/contribute#runs",
  },
  {
    icon: Sparkles,
    accent: "text-emerald-400 border-emerald-500/30 bg-emerald-500/10",
    title: "Contribute Both",
    desc: "Pair your daily $DIEM allowance window with local sandbox compute for maximum benchmark coverage & research quota.",
    href: "/contribute#both",
  },
  {
    icon: FileCode2,
    accent: "text-violet-400 border-violet-500/30 bg-violet-500/10",
    title: "Scenario & Benchmark Design",
    desc: "Add new BenchmarkAdapters, staleness traps, or private held-out questions with synthetic offline smoke packs.",
    href: "/contribute#scenarios",
  },
  {
    icon: ArrowLeftRight,
    accent: "text-rose-400 border-rose-500/30 bg-rose-500/10",
    title: "Memory & Handoff Proficiency",
    desc: "Submit plug-in memory systems (notes, uniichat, soul-log, abliterated variants) and test cross-harness memory transfer.",
    href: "/contribute#handoff",
  },
];

export default function LandingPage() {
  const summary = loadSummary();
  const topMem = summary.pareto
    .filter((p) => p.variant === "mem")
    .sort((a, b) => b.accuracy_pct - a.accuracy_pct)[0];

  return (
    <div className="grid-backdrop">
      {/* Hero */}
      <section className="mx-auto max-w-7xl px-4 pb-16 pt-20 sm:px-6 lg:px-8">
        <div className="max-w-3xl">
          <div className="mb-6 inline-flex items-center gap-2 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 font-mono text-xs text-emerald-300">
            <ShieldCheck className="h-3.5 w-3.5" />
            <span>Verifiable Agent Memory Eval · Notarized by Gateway v2</span>
          </div>

          <h1 className="text-4xl font-bold tracking-tight text-white sm:text-6xl">
            Stop guessing which agent memory actually{" "}
            <span className="bg-gradient-to-r from-emerald-400 via-teal-300 to-sky-400 bg-clip-text text-transparent">
              remembers under budget.
            </span>
          </h1>

          <p className="mt-6 text-lg leading-relaxed text-slate-300">
            <strong>MemoryBenchmark</strong> is an open, reproducible arena measuring coding-agent
            memory systems — from flat notes and binary summary trees (<code className="text-emerald-300">uniichat</code>) to
            canonical CRDT logs (<code className="text-emerald-300">soul-log</code>) and abliterated/custom designs —
            inside real harnesses (<strong>Pi</strong>, extensible to Claude Code &amp; OpenClaw) on{" "}
            <strong>LongMemEval-V2</strong>, funded by pooled <strong>$DIEM</strong> inference on Base.
          </p>

          <div className="mt-8 flex flex-wrap items-center gap-3">
            <Link
              href="/arena"
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-5 py-3 text-sm font-semibold text-slate-950 shadow-lg shadow-emerald-500/20 transition hover:bg-emerald-400"
            >
              <span>Enter the Arena</span>
              <ArrowRight className="h-4 w-4" />
            </Link>
            <Link
              href="/contribute"
              className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-900/80 px-5 py-3 text-sm font-semibold text-slate-100 transition hover:border-slate-500 hover:bg-slate-800"
            >
              <span>How to Contribute</span>
            </Link>
            <Link
              href="/treasury"
              className="inline-flex items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm font-semibold text-amber-300 transition hover:bg-amber-500/20"
            >
              <Coins className="h-4 w-4" />
              <span>$DIEM Compute Pool</span>
            </Link>
          </div>
        </div>

        {/* Live Metrics Strip */}
        <div className="mt-14 grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div className="rounded-xl border border-slate-800 bg-[#0e131f]/90 p-5">
            <div className="font-mono text-xs uppercase tracking-wider text-slate-400">
              Graded Trials
            </div>
            <div className="mt-2 font-mono text-3xl font-bold text-white">
              {summary.stats.graded_trials}
              <span className="ml-1.5 text-sm font-normal text-slate-500">
                / {summary.stats.total_trials}
              </span>
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-[#0e131f]/90 p-5">
            <div className="font-mono text-xs uppercase tracking-wider text-slate-400">
              Memory Systems
            </div>
            <div className="mt-2 font-mono text-3xl font-bold text-white">
              {summary.stats.memory_systems}
            </div>
            <div className="mt-1 text-xs text-slate-400">
              {summary.systems.map((s) => s.name).join(" · ") || "none · notes · oracle · uniichat"}
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-[#0e131f]/90 p-5">
            <div className="font-mono text-xs uppercase tracking-wider text-slate-400">
              Top Memory (mem)
            </div>
            <div className="mt-2 font-mono text-3xl font-bold text-emerald-400">
              {topMem ? `${topMem.accuracy_pct.toFixed(1)}%` : "—"}
            </div>
            <div className="mt-1 font-mono text-xs text-slate-400">
              {topMem ? `${topMem.condition} @ ${topMem.mean_diem.toFixed(4)} DIEM` : "Awaiting runs"}
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-[#0e131f]/90 p-5">
            <div className="font-mono text-xs uppercase tracking-wider text-slate-400">
              Daily $DIEM Pool
            </div>
            <div className="mt-2 font-mono text-3xl font-bold text-amber-400">
              {summary.stats.daily_pool_diem.toFixed(1)}
              <span className="ml-1 text-sm font-normal text-slate-400">DIEM/day</span>
            </div>
            <div className="mt-1 font-mono text-xs text-slate-400">
              {summary.stats.total_diem_spent.toFixed(4)} DIEM recorded
            </div>
          </div>
        </div>
      </section>

      {/* Architecture Pipeline */}
      <section className="border-y border-slate-800/80 bg-[#090d16]/90 py-16">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
            <div>
              <div className="font-mono text-xs uppercase tracking-widest text-emerald-400">
                Verifiable by Construction
              </div>
              <h2 className="mt-2 text-2xl font-bold text-white sm:text-3xl">
                Three-Axis Extensible Architecture
              </h2>
            </div>
            <p className="max-w-md text-sm text-slate-400">
              <strong>Harnesses</strong> × <strong>Benchmarks</strong> × <strong>Memory Systems</strong>{" "}
              decoupled by content-addressed <code className="text-slate-200">/memlab/memory</code>{" "}
              checkpoints and a strictly stateless Notary Gateway.
            </p>
          </div>

          <div className="mt-10 grid gap-4 md:grid-cols-5">
            {PIPELINE_STEPS.map((s) => (
              <div
                key={s.step}
                className="flex flex-col rounded-xl border border-slate-800 bg-[#0e131f] p-5"
              >
                <span className="font-mono text-xs font-bold text-emerald-400">{s.step}</span>
                <h3 className="mt-2 text-sm font-semibold text-white">{s.title}</h3>
                <p className="mt-2 text-xs leading-relaxed text-slate-400">{s.desc}</p>
              </div>
            ))}
          </div>

          <div className="mt-6 grid gap-4 sm:grid-cols-3">
            <div className="flex items-start gap-3 rounded-lg border border-slate-800/80 bg-[#0c111c] p-4">
              <Lock className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
              <div className="text-xs text-slate-300">
                <strong className="text-white">Unbuyable Leaderboard:</strong> Equal standard
                allocation per system on held-out items + accuracy at fixed per-question budget.
              </div>
            </div>
            <div className="flex items-start gap-3 rounded-lg border border-slate-800/80 bg-[#0c111c] p-4">
              <GitBranch className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
              <div className="text-xs text-slate-300">
                <strong className="text-white">Cross-Harness Portability:</strong> Study in Pi,
                checkpoint <code className="text-slate-200">/memlab/memory</code>, probe in Claude
                Code or OpenClaw — testing true substrate handoff.
              </div>
            </div>
            <div className="flex items-start gap-3 rounded-lg border border-slate-800/80 bg-[#0c111c] p-4">
              <Layers className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
              <div className="text-xs text-slate-300">
                <strong className="text-white">No-Loss $DIEM Treasury:</strong> Spending daily
                Venice inference allowance preserves 100% of staked $DIEM principal on Base.
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* 5 Ways to Contribute */}
      <section className="mx-auto max-w-7xl px-4 py-16 sm:px-6 lg:px-8">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
          <div>
            <div className="font-mono text-xs uppercase tracking-widest text-amber-400">
              Open Research Collective
            </div>
            <h2 className="mt-2 text-2xl font-bold text-white sm:text-3xl">
              Five Ways to Contribute
            </h2>
          </div>
          <Link
            href="/contribute"
            className="inline-flex items-center gap-1.5 text-sm font-semibold text-emerald-400 hover:text-emerald-300"
          >
            <span>Read full contributor instructions</span>
            <ArrowRight className="h-4 w-4" />
          </Link>
        </div>

        <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {CONTRIBUTE_CARDS.map(({ icon: Icon, accent, title, desc, href }) => (
            <Link
              key={title}
              href={href}
              className="group flex flex-col justify-between rounded-xl border border-slate-800 bg-[#0e131f] p-5 transition hover:border-slate-600 hover:bg-[#131a2a]"
            >
              <div>
                <div className={`inline-flex rounded-lg border p-2 ${accent}`}>
                  <Icon className="h-4 w-4" />
                </div>
                <h3 className="mt-4 text-sm font-semibold text-white group-hover:text-emerald-300">
                  {title}
                </h3>
                <p className="mt-2 text-xs leading-relaxed text-slate-400">{desc}</p>
              </div>
              <span className="mt-4 inline-flex items-center gap-1 font-mono text-[11px] text-slate-400 group-hover:text-white">
                Guide <ArrowRight className="h-3 w-3" />
              </span>
            </Link>
          ))}
        </div>
      </section>
    </div>
  );
}
